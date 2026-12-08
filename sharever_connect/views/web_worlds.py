"""Worlds on sharever.app, managed from Connect (contract 2.8, appParity).

The card lists every world the player can see on sharever.app with the site's own status ("Running
on Anna's PC", "Host PC offline"), so Connect and the website never disagree. Owners and admins edit
settings and mods, privacy, members and backups here; owners delete. Everything goes through
SocialModel.call (one checked 2.8 request at a time, the site's 30-a-minute limit respected: the list
loads when the page opens, at most every LIST_GAP seconds, or on Refresh).

Passwords never travel through these screens: a world's password is set on the PC that hosts it.
"""

import time
import uuid

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QMenu, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget)

from ..ark_worlds import MAPS
from ..components import Dialog, Pill, button, card, confirm, divider, label, line_edit
from .state import map_name

LIST_GAP = 30          # seconds between automatic reloads of the list
STATUS_TONES = {"running": "success", "starting": "warning", "preparing": "warning", "stopping": "warning",
                "error": "error", "needs_attention": "error", "host_offline": "error"}
STATUS_WORDS = {"not_started": "Not started yet", "preparing": "Preparing", "starting": "Starting",
                "running": "Running", "stopping": "Stopping", "stopped": "Stopped", "error": "Needs attention",
                "needs_attention": "Needs attention", "host_offline": "Host PC offline"}
PRIVACY_CHOICES = (("private", "Only you"), ("crew", "Your crew"), ("invite", "Invited friends"))
PRESETS = (("custom", "Standard"), ("relaxed", "Relaxed"), ("boosted", "Boosted"))
EDITORS = ("owner", "admin")
# Game Studio basics editable here; everything else stays as it is on sharever.app.
SWITCHES = (("serverPVE", "PvE: players can’t hurt each other"), ("EnablePvPGamma", "Gamma allowed"),
            ("ShowFloatingDamageText", "Show damage numbers"))


def status_text(world):
    """What the site says about a world, in the website's words."""
    status = world.get("status") or ""
    word = world.get("statusLabel") or STATUS_WORDS.get(status, status.replace("_", " ").capitalize() or "Unknown")
    host = world.get("hostName")
    if status == "running":
        if world.get("hostIsThisDevice"):
            return "Running on this PC"
        if host:
            return f"Running on {host}’s PC"
    return word


def new_key():
    return uuid.uuid4().hex


class WebWorldsCard(QWidget):
    """Worlds on sharever.app. Shown only while sharever.app takes 2.8 calls from Connect."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.worlds = []
        self.loaded_at = 0.0
        self.loading = False
        frame, layout = card(spacing=0, margins=(0, 6, 0, 8))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setContentsMargins(18, 8, 18, 6)
        top.addWidget(label("On sharever.app", "row-title"))
        top.addStretch()
        self.reload = button("Refresh", self.load, "ghost", "Refresh")
        top.addWidget(self.reload)
        self.create = button("New web world", self.create_world, "secondary", "Plus")
        self.create.setToolTip("Make a world on sharever.app: your crew sees it there and can host it")
        top.addWidget(self.create)
        layout.addLayout(top)
        self.note = label("Every world you can see on sharever.app, with what the website shows.", "small", wrap=True)
        self.note.setContentsMargins(18, 0, 18, 6)
        layout.addWidget(self.note)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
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
        """Show or hide with the site's support; with ``load`` (the page opened), load when it's due."""
        self.setVisible(self.available)
        if load and self.available and not self.loading and time.monotonic() - self.loaded_at > LIST_GAP:
            self.load()

    def load(self):
        if not self.available or self.loading:
            return

        def done(reply, error, code):
            self.loading = False
            self.reload.setEnabled(True)
            if error:
                self.note.setText(error)
                return
            self.loaded_at = time.monotonic()
            self.worlds = list(reply.get("worlds") or [])
            self.note.setText("Every world you can see on sharever.app, with what the website shows."
                              if self.worlds else "No worlds on sharever.app yet. Make one with New web world.")
            self.draw()

        self.loading = True
        self.reload.setEnabled(False)
        if not self.social.call("worlds/list", {}, done, "load your worlds"):
            self.loading = False
            self.reload.setEnabled(True)

    def draw(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for index, world in enumerate(self.worlds):
            if index:
                self.rows.addWidget(divider())
            self.rows.addWidget(self.world_row(world))

    def world_row(self, world):
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(label(world.get("name") or "World", "row-title"))
        details = [map_name(world.get("mapId") or ""), (world.get("role") or "").capitalize()]
        if world.get("crewName"):
            details.append(f"Crew: {world['crewName']}")
        if world.get("modsCount"):
            details.append(f"{world['modsCount']} mod" + ("" if world["modsCount"] == 1 else "s"))
        if world.get("passwordProtected"):
            details.append("Password")
        words.addWidget(label(" · ".join(part for part in details if part), "small"))
        layout.addLayout(words, 1)
        status = world.get("status") or ""
        pill = Pill(status_text(world), STATUS_TONES.get(status, "neutral"))
        layout.addWidget(pill, 0, Qt.AlignmentFlag.AlignVCenter)
        editor = world.get("role") in EDITORS
        settings = button("Settings…" if editor else "View…", lambda checked=False, w=world: self.open_settings(w),
                          "secondary")
        settings.setAccessibleName(f"Settings of {world.get('name')}")
        layout.addWidget(settings, 0, Qt.AlignmentFlag.AlignVCenter)
        more = button("More", None, "ghost")
        more.setAccessibleName(f"More for {world.get('name')}")
        menu = QMenu(more)
        owner = world.get("role") == "owner"
        if owner:
            menu.addAction("Who can join…").triggered.connect(lambda checked=False, w=world: self.privacy(w))
        menu.addAction("Members…").triggered.connect(lambda checked=False, w=world: self.members(w))
        if editor:
            menu.addAction("Back up now").triggered.connect(lambda checked=False, w=world: self.backup(w))
        menu.addAction("Backups…").triggered.connect(lambda checked=False, w=world: self.backups(w))
        if editor and status == "running" and not world.get("hostIsThisDevice"):
            menu.addAction("Message players…").triggered.connect(lambda checked=False, w=world: self.message(w))
        if editor and status in ("error", "needs_attention"):
            menu.addAction("Mark as stopped").triggered.connect(lambda checked=False, w=world: self.mark_stopped(w))
        menu.addSeparator()
        if owner:
            menu.addAction("Delete world…").triggered.connect(lambda checked=False, w=world: self.delete(w))
        else:
            menu.addAction("Leave world…").triggered.connect(lambda checked=False, w=world: self.leave(w))
        more.setMenu(menu)
        line.menu = menu
        layout.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        line.setAccessibleName(f"{world.get('name')}, {status_text(world)}")
        return line

    # Actions ---------------------------------------------------------------------------------
    def simple(self, path, body, success, action):
        """A call whose answer is just ok: a toast, then the list again."""
        def done(_, error, code):
            if error:
                self.ctx.toast(f"Couldn’t {action}", error, "error")
                return
            self.ctx.toast(success, "", "success")
            self.loaded_at = 0.0
            self.load()

        if not self.social.call(path, body, done, action):
            self.ctx.toast("Try again in a moment", "Connect is busy with sharever.app.", "info")

    def open_settings(self, world):
        def loaded(reply, error, code):
            if error:
                self.ctx.toast("Couldn’t open the settings", error, "error")
                return
            dialog = WorldSettingsDialog(self.window(), reply)
            if dialog.exec() != Dialog.DialogCode.Accepted or not reply.get("canEdit"):
                return
            changes = dialog.changes()
            if changes:
                self.save_settings(world, reply, changes)

        self.social.call("worlds/get", {"worldId": world["worldId"]}, loaded, "open the settings")

    def save_settings(self, world, current, changes):
        def saved(_, error, code):
            if error is None:
                self.ctx.toast("Settings saved", "sharever.app sends them to the host PC.", "success")
                self.loaded_at = 0.0
                self.load()
            elif code == "stale_revision":   # someone else saved first: show theirs and ask again
                self.ctx.toast("This world changed meanwhile", error, "info")
                self.open_settings(world)
            else:
                self.ctx.toast("Couldn’t save the settings", error, "error")

        self.social.call("worlds/update", {"worldId": current["worldId"], "expectedRevision": current["revision"],
                                           **changes}, saved, "save the world’s settings")

    def create_world(self):
        crews = tuple((crew.crew_id, crew.name) for crew in (getattr(self.social, "crews", ()) or ()))
        dialog = CreateWorldDialog(self.window(), crews)
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        self.simple("worlds/create", dialog.request(), "World made on sharever.app", "make the world")

    def privacy(self, world):
        crews = tuple((crew.crew_id, crew.name) for crew in (getattr(self.social, "crews", ()) or ()))
        dialog = Dialog(self.window(), f"Who can join {world.get('name')}?", "", confirm="Save")
        choice = QComboBox()
        for value, text in PRIVACY_CHOICES:
            choice.addItem(text, value)
        choice.setCurrentIndex(max(0, choice.findData(world.get("privacy"))))
        dialog.body.addWidget(choice)
        crew = QComboBox()
        for crew_id, name in crews:
            crew.addItem(name or "Crew", crew_id)
        crew.setCurrentIndex(max(0, crew.findData(world.get("crewId"))))
        dialog.body.addWidget(crew)
        crew.setVisible(choice.currentData() == "crew")
        choice.currentIndexChanged.connect(lambda *_: crew.setVisible(choice.currentData() == "crew"))
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        body = {"worldId": world["worldId"], "privacy": choice.currentData()}
        if body["privacy"] == "crew":
            if crew.currentData() is None:
                self.ctx.toast("Pick a crew first", "Make or join a crew on the Friends page.", "info")
                return
            body["crewId"] = crew.currentData()
        self.simple("worlds/privacy", body, "Saved who can join", "change who can join")

    def members(self, world):
        owner = world.get("role") == "owner"

        def loaded(result, error):
            if error:
                self.ctx.toast("Couldn’t read the members", error, "error")
                return
            dialog = Dialog(self.window(), f"Members of {world.get('name')}", "", confirm="Close", cancel=None)
            for person in result.members:
                line = QHBoxLayout()
                line.addWidget(label(person.label, "body"), 1)
                line.addWidget(label((person.role or "player").capitalize(), "small"))
                if owner and person.role != "owner":
                    other = "player" if person.role == "admin" else "admin"
                    role = button("Make player" if other == "player" else "Make admin",
                                  lambda checked=False, p=person, r=other: (dialog.accept(), self.simple(
                                      "worlds/member-role", {"worldId": world["worldId"], "userId": p.user_id, "role": r},
                                      "Role changed", "change the role")), "ghost")
                    remove = button("Remove", lambda checked=False, p=person: (dialog.accept(), self.remove_member(world, p)),
                                    "ghost")
                    line.addWidget(role)
                    line.addWidget(remove)
                dialog.body.addLayout(line)
            if not result.members:
                dialog.body.addWidget(label("Nobody else yet.", "muted"))
            dialog.exec()

        self.social.members(world["worldId"], loaded)

    def remove_member(self, world, person):
        if confirm(self.window(), f"Remove {person.label}?", f"They can’t join {world.get('name')} any more.",
                   "Remove", destructive=True):
            self.simple("worlds/member-remove", {"worldId": world["worldId"], "userId": person.user_id},
                        f"{person.label} was removed", "remove them")

    def backup(self, world):
        self.simple("worlds/backup", {"worldId": world["worldId"], "idempotencyKey": new_key()},
                    "Backup asked for", "back up the world")

    def backups(self, world):
        def loaded(reply, error, code):
            if error:
                self.ctx.toast("Couldn’t read the backups", error, "error")
                return
            dialog = Dialog(self.window(), f"Backups of {world.get('name')}",
                            "The newest saves sharever.app knows about. Put one back from Worlds on the PC that has it.",
                            confirm="Close", cancel=None)
            roles = {"source": "Host’s save", "replica": "Handover copy", "crew_replica": "Crew copy"}
            for item in reply.get("snapshots") or ():
                size = item.get("sizeBytes")
                text = " · ".join(part for part in (
                    (item.get("createdAt") or "")[:16].replace("T", " "), roles.get(item.get("role"), ""),
                    f"{size / 1048576:.1f} MB" if isinstance(size, int) else "") if part)
                dialog.body.addWidget(label(text, "body"))
            if not reply.get("snapshots"):
                dialog.body.addWidget(label("No backups yet.", "muted"))
            dialog.exec()

        self.social.call("worlds/snapshots", {"worldId": world["worldId"]}, loaded, "read the backups")

    def message(self, world):
        dialog = Dialog(self.window(), f"Message everyone in {world.get('name')}",
                        "They see it in the game’s chat.", confirm="Send")
        text = line_edit("Your message")
        text.setMaxLength(200)
        dialog.body.addWidget(text)
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        words = " ".join(text.text().split())
        if words:
            self.simple("worlds/admin", {"worldId": world["worldId"], "action": "broadcast", "message": words,
                                         "idempotencyKey": new_key()}, "Message sent", "send the message")

    def mark_stopped(self, world):
        self.simple("worlds/mark-stopped", {"worldId": world["worldId"]}, "Marked as stopped", "mark it stopped")

    def delete(self, world):
        name = world.get("name") or ""
        dialog = Dialog(self.window(), f"Delete {name}?",
                        "It’s deleted on sharever.app for everyone. Saves on PCs stay as backups. Type the world’s "
                        "name to confirm.", confirm="Delete world", destructive=True)
        typed = line_edit(name)
        dialog.body.addWidget(typed)
        dialog.confirm_button.setEnabled(False)
        typed.textChanged.connect(lambda text: dialog.confirm_button.setEnabled(text.strip() == name.strip()))
        if dialog.exec() != Dialog.DialogCode.Accepted or typed.text().strip() != name.strip():
            return
        self.simple("worlds/delete", {"worldId": world["worldId"], "confirmName": typed.text().strip()},
                    f"{name} was deleted", "delete the world")

    def leave(self, world):
        if confirm(self.window(), f"Leave {world.get('name')}?", "You won’t see it or join it any more, until "
                   "you’re invited again.", "Leave", destructive=True):
            self.simple("worlds/leave", {"worldId": world["worldId"]}, "You left the world", "leave the world")


class WorldSettingsDialog(Dialog):
    """A web world's name, map, Game Studio basics and mods. Read-only for players."""

    def __init__(self, parent, world):
        editable = bool(world.get("canEdit"))
        super().__init__(parent, world.get("name") or "World settings",
                         "Saved on sharever.app; the host PC gets them at the next start." if editable
                         else "Only the owner and admins can change these.",
                         confirm="Save" if editable else "Close", cancel="Cancel" if editable else None)
        self.world = world
        self.setMinimumWidth(520)
        self.name = line_edit("World name")
        self.name.setText(world.get("name") or "")
        self.name.setMaxLength(60)
        self.body.addWidget(label("Name", "row-title"))
        self.body.addWidget(self.name)
        self.map = QComboBox()
        for key in MAPS:
            self.map.addItem(map_name(key), key)
        if world.get("mapId") and self.map.findData(world["mapId"]) < 0:
            self.map.addItem(map_name(world["mapId"]), world["mapId"])
        self.map.setCurrentIndex(max(0, self.map.findData(world.get("mapId"))))
        self.body.addWidget(label("Map", "row-title"))
        self.body.addWidget(self.map)
        settings = world.get("settings") or {}
        self.players = QSpinBox()
        self.players.setRange(1, 70)
        self.players.setValue(int(settings.get("MaxPlayers") or 10))
        self.body.addWidget(label("Most players at once", "row-title"))
        self.body.addWidget(self.players)
        self.switches = {}
        for key, text in SWITCHES:
            box = QCheckBox(text)
            box.setChecked(bool(settings.get(key, True)))
            self.switches[key] = box
            self.body.addWidget(box)
        self.mods = []
        mods = world.get("mods") or []
        if mods:
            self.body.addWidget(label(f"Mods · {len(mods)}", "row-title"))
            for mod in mods:
                box = QCheckBox(mod.get("label") or f"Workshop item {mod['id']}")
                box.setChecked(bool(mod.get("enabled")))
                self.mods.append((mod, box))
                self.body.addWidget(box)
        raw = "\n".join(part for part in (world.get("iniOverrides") or "", world.get("gameIniOverrides") or "") if part)
        if raw:
            self.body.addWidget(label("Extra INI lines (edit on sharever.app)", "row-title"))
            text = QPlainTextEdit(raw)
            text.setReadOnly(True)
            text.setMaximumHeight(120)
            self.body.addWidget(text)
        for widget in (self.name, self.map, self.players, *self.switches.values(), *(box for _, box in self.mods)):
            widget.setEnabled(editable)

    def changes(self):
        """Only what changed, for worlds/update."""
        world, out = self.world, {}
        name = " ".join(self.name.text().split())
        if name and name != world.get("name"):
            out["name"] = name
        if self.map.currentData() != world.get("mapId"):
            out["mapId"] = self.map.currentData()
        before = world.get("settings") or {}
        settings = {}
        if self.players.value() != before.get("MaxPlayers"):
            settings["MaxPlayers"] = self.players.value()
        for key, box in self.switches.items():
            if box.isChecked() != bool(before.get(key, True)):
                settings[key] = box.isChecked()
        if settings:
            out["settings"] = settings
        mods = [{**mod, "enabled": box.isChecked()} for mod, box in self.mods]
        if any(box.isChecked() != bool(mod.get("enabled")) for mod, box in self.mods):
            out["mods"] = mods          # mods are replaced whole, order kept
        return out


class CreateWorldDialog(Dialog):
    def __init__(self, parent, crews=()):
        super().__init__(parent, "New world on sharever.app",
                         "PvE, gamma and damage numbers start on. Change anything later in Settings.", confirm="Create")
        self.name = line_edit("World name")
        self.name.setMaxLength(60)
        self.body.addWidget(self.name)
        self.map = QComboBox()
        for key in MAPS:
            self.map.addItem(map_name(key), key)
        self.body.addWidget(self.map)
        self.privacy = QComboBox()
        for value, text in PRIVACY_CHOICES:
            if value != "crew" or crews:
                self.privacy.addItem(text, value)
        self.body.addWidget(self.privacy)
        self.crew = QComboBox()
        for crew_id, name in crews:
            self.crew.addItem(name or "Crew", crew_id)
        self.body.addWidget(self.crew)
        self.crew.setVisible(False)
        self.privacy.currentIndexChanged.connect(lambda *_: self.crew.setVisible(self.privacy.currentData() == "crew"))
        self.preset = QComboBox()
        for value, text in PRESETS:
            self.preset.addItem(text, value)
        self.body.addWidget(self.preset)
        self.here = QCheckBox("Host it on this PC")
        self.here.setChecked(True)
        self.body.addWidget(self.here)
        self.confirm_button.setEnabled(False)
        self.name.textChanged.connect(lambda text: self.confirm_button.setEnabled(bool(text.strip())))

    def request(self):
        out = {"name": " ".join(self.name.text().split()), "mapId": self.map.currentData(),
               "privacy": self.privacy.currentData(), "preset": self.preset.currentData(),
               "hostThisDevice": self.here.isChecked()}
        if out["privacy"] == "crew":
            out["crewId"] = self.crew.currentData()
        return out
