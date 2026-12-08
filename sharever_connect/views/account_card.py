"""Your Sharever profile and PCs, managed from Settings (contract 2.8, appParity).

The profile (display name and handle) and the list of linked PCs come from sharever.app when the
Settings page opens (at most every LOAD_GAP seconds). Removing this PC unlinks it at once: sharever.app
answers once, then every call from this PC is refused, so Connect asks plainly first.
"""

import re
import time

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import Dialog, Pill, button, card, confirm, label, line_edit

LOAD_GAP = 30
HANDLE = re.compile(r"[a-z0-9_]{3,20}")


def seen_text(device):
    if device.get("online"):
        return "Online now"
    when = (device.get("lastSeenAt") or "")[:16].replace("T", " ")
    return f"Last seen {when}" if when else "Not seen yet"


class AccountCard(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.loaded_at = 0.0
        self.profile = {}
        self.devices = []
        frame, layout = card(spacing=8, margins=(18, 14, 18, 14))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        layout.addWidget(label("Your profile", "row-title"))
        self.name = line_edit("Display name")
        self.name.setMaxLength(40)
        self.name.setAccessibleName("Display name")
        self.handle = line_edit("Handle, like alex_92")
        self.handle.setMaxLength(20)
        self.handle.setAccessibleName("Handle")
        fields = QHBoxLayout()
        fields.addWidget(self.name, 1)
        fields.addWidget(self.handle, 1)
        self.save = button("Save", self.save_profile, "secondary")
        fields.addWidget(self.save)
        layout.addLayout(fields)
        self.note = label("Friends find you by your handle: 3 to 20 lowercase letters, numbers or _.", "small", wrap=True)
        layout.addWidget(self.note)
        layout.addWidget(label("Your PCs", "row-title"))
        self.rows = QVBoxLayout()
        self.rows.setSpacing(4)
        layout.addLayout(self.rows)
        self.hide()

    @property
    def social(self):
        return getattr(self.ctx, "social", None)

    @property
    def available(self):
        social = self.social
        return bool(social is not None and getattr(social, "available", False) and getattr(social, "parity", False))

    def refresh(self, load=False):
        self.setVisible(self.available)
        if load and self.available and time.monotonic() - self.loaded_at > LOAD_GAP:
            self.load()

    def load(self):
        self.loaded_at = time.monotonic()

        def profile(reply, error, code):
            if error:
                self.note.setText(error)
                return
            self.profile = reply
            self.name.setText(reply.get("displayName") or "")
            self.handle.setText(reply.get("handle") or "")

        def devices(reply, error, code):
            if error:
                return
            self.devices = list(reply.get("devices") or [])
            self.draw()

        self.social.call("account/profile", {}, profile, "read your profile")
        self.social.call("devices/list", {}, devices, "read your PCs")

    def draw(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for device in self.devices:
            line = QWidget()
            layout = QHBoxLayout(line)
            layout.setContentsMargins(0, 2, 0, 2)
            words = QVBoxLayout()
            words.setSpacing(1)
            words.addWidget(label(device.get("name") or "PC", "body"))
            words.addWidget(label(" · ".join(part for part in (
                seen_text(device), f"Connect {device['agentVersion']}" if device.get("agentVersion") else "")
                if part), "small"))
            layout.addLayout(words, 1)
            if device.get("isThisDevice"):
                layout.addWidget(Pill("This PC", "accent"))
            remove = button("Remove", lambda checked=False, d=device: self.revoke(d), "ghost")
            remove.setAccessibleName(f"Remove {device.get('name') or 'PC'}")
            layout.addWidget(remove)
            self.rows.addWidget(line)

    def save_profile(self):
        body = {}
        name = " ".join(self.name.text().split())
        handle = self.handle.text().strip().lstrip("@").lower()
        if name and name != (self.profile.get("displayName") or ""):
            body["displayName"] = name
        if handle != (self.profile.get("handle") or ""):
            if not HANDLE.fullmatch(handle):
                self.note.setText("A handle is 3 to 20 lowercase letters, numbers or _.")
                return
            body["handle"] = handle
        if not body:
            return

        def done(_, error, code):
            self.save.setEnabled(True)
            if error:
                self.note.setText("That handle is taken. Try another one." if code == "conflict" else error)
                return
            self.profile.update(body)
            self.note.setText("Saved. Friends see it on sharever.app and in Connect.")
            self.ctx.toast("Profile saved", "", "success")

        self.save.setEnabled(False)
        if not self.social.call("account/profile-set", body, done, "save your profile"):
            self.save.setEnabled(True)

    def revoke(self, device):
        name = device.get("name") or "this PC"
        if device.get("isThisDevice"):
            dialog = Dialog(self.window(), "Remove this PC?",
                            "Connect is unlinked right away: it stops hosting web worlds, copying saves for your "
                            "crew and showing friends. Your worlds and saves stay on this PC. Link it again from "
                            "Home whenever you like.", confirm="Remove this PC", destructive=True)
            if dialog.exec() != Dialog.DialogCode.Accepted:
                return
        elif not confirm(self.window(), f"Remove {name}?", "It’s unlinked from your account. Its worlds and saves "
                         "stay on it; link it again from Connect on that PC.", "Remove", destructive=True):
            return

        def done(_, error, code):
            if error:
                self.ctx.toast(f"Couldn’t remove {name}", error, "error")
                return
            self.ctx.toast(f"{name} was removed", "", "success")
            self.devices = [item for item in self.devices if item is not device]
            self.draw()

        self.social.call("devices/revoke", {"deviceId": device["deviceId"]}, done, "remove the PC")
