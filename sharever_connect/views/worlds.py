"""Worlds: every world kept on this PC, with one clear action each."""

import uuid
from html import escape
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLineEdit, QMenu, QSpinBox, QVBoxLayout, QWidget)

from ..components import Dialog, Pill, Toggle, button, card, confirm, divider, icon, label, row
from ..pages import header, page
from ..social import privacy_text
from .common import HOSTING, SETTINGS, map_badge
from .network import CrewWorldsCard
from .state import ago, first_start_text, map_name, size_text
from ..crew_hosting import saved_text
from .web_worlds import WebWorldsCard
from ..world_access import DEFAULT_LOCAL_PLAYERS, MAX_PLAYERS, PASSWORD_RULE, Access, valid_password

REASONS = {
    "manual": "Saved by you",
    "automatic": "Automatic",
    "autosave": "ARK autosave",
    "pre-stop": "When the world stopped",
    "pre-restore": "Before a restore",
    "pre-delete": "When the world was deleted",
}

DELETE_TEXT = ("Connect removes {title} from this PC. A backup of its saves is kept first, so you can bring it "
               "back from Recently deleted on this page.")
DELETE_WEB_TEXT = ("This world was created on sharever.app. Deleting it here only removes this PC’s copy: the "
                   "world stays on sharever.app, and if the website starts it on this PC again it starts without "
                   "these saves unless you bring it back first. To delete it for everyone, delete it on "
                   "sharever.app too.")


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


def delete_blocked_reason(ctx, world, is_current):
    hosting = ctx.hosting
    if hosting is None:
        return "Hosting isn’t available in this build."
    if is_current:
        return "Stop this world first. A running world can’t be deleted."
    if hosting.busy:
        return "Connect is finishing another step."
    active = hosting.active()
    if active is None:
        return "Connect is still checking whether a world is running."
    if active:
        return "Stop the running world first."
    return ""


class DeleteWorldDialog(Dialog):
    """Confirm deleting one world; says what happens to its saves and, for web worlds, on the site."""

    def __init__(self, parent, world, deleted_on_web=False):
        super().__init__(parent, f"Delete {world.title}?", DELETE_TEXT.format(title=world.title),
                         confirm="Delete world", destructive=True)
        self.web = None
        if world.studio and not deleted_on_web:
            self.web = label(DELETE_WEB_TEXT, "small", wrap=True)
            self.body.addWidget(self.web)


def web_requests(ctx):
    """True when Connect can start web worlds itself through sharever.app (contract 2.6)."""
    social = getattr(ctx, "social", None)
    return bool(social is not None and getattr(social, "available", False) and getattr(social, "requests", False))


def web_world_id(world):
    """The sharever.app world id of a world from the website, or None for a world made on this PC."""
    if not world.studio:
        return None
    try:
        return str(uuid.UUID(hex=world.key))
    except (TypeError, ValueError):
        return None


def deleted_on_web(ctx, world):
    """True when sharever.app deleted this web world; Connect keeps it as a local copy of the saves."""
    hosting = getattr(ctx, "hosting", None)
    if not world.studio or hosting is None or not hasattr(hosting, "web_deleted"):
        return False
    try:
        return hosting.web_deleted(world) is True
    except Exception:
        return False


def invite_blocked_reason(ctx, world):
    social = getattr(ctx, "social", None)
    if web_world_id(world) is None:
        return "Only worlds from sharever.app can have invited friends. Create one on the website."
    if deleted_on_web(ctx, world):
        return "This world was deleted on sharever.app."
    if social is None:
        return "Friends aren’t available in this build."
    return social.gate()


ACCESS_TEXT = ("A password stops anyone who finds your world in ARK’s server list from joining. Share it with "
               "your friends: ARK asks for it when they join. It stays on this PC and is never sent to sharever.app.")
ACCESS_RUNNING = "Your world is running: the change applies the next time it starts."
PLAY_SWITCHES = (
    ("pve", "PvE: play together", "Players can’t hurt each other, each other’s dinos or bases."),
    ("gamma", "Allow gamma", "Players may brighten dark nights and caves with the gamma console command."),
    ("damage", "Show damage numbers", "Damage floats up as numbers from whatever you hit."),
)


def play_text(style):
    """"PvE · Gamma on" for a world's (pve, gamma, damage); "" when unknown."""
    if not style:
        return ""
    return f"{'PvE' if style[0] else 'PvP'} · Gamma {'on' if style[1] else 'off'}"


class AccessDialog(Dialog):
    """Server password and player limit for one world, kept on this PC (world_access)."""

    def __init__(self, parent, world, access, running=False, style=None, web_limit=None):
        super().__init__(parent, f"World settings · {world.title}", ACCESS_TEXT, confirm="Save")
        self.world = world
        self.kept = access
        self.password = QLineEdit(access.password)
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("No password")
        self.password.setMaxLength(32)
        self.password.setAccessibleName("Server password")
        self.show_password = QCheckBox("Show password")
        self.show_password.toggled.connect(lambda shown: self.password.setEchoMode(
            QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password))
        self.body.addWidget(label("Server password", "row-title"))
        self.body.addWidget(self.password)
        self.body.addWidget(self.show_password)
        self.body.addWidget(label(PASSWORD_RULE + " Leave it empty for no password.", "small", wrap=True))
        self.players = QSpinBox()
        self.players.setRange(*MAX_PLAYERS)
        self.players.setAccessibleName("Most players at once")
        self.body.addWidget(label("Most players at once", "row-title"))
        if world.studio:
            # Game Studio on sharever.app owns it, so the website and the server list always agree.
            shown = f"{web_limit} · " if web_limit else ""
            self.body.addWidget(label(shown + "Set in Game Studio on sharever.app.", "small", wrap=True))
        else:
            self.body.addWidget(self.players)
            self.players.setValue(access.max_players or DEFAULT_LOCAL_PLAYERS)
        # How a world made on this PC plays. Web worlds take these from Game Studio on sharever.app.
        self.switches = {}
        if not world.studio and style is not None:   # unknown: left as it is
            self.body.addWidget(label("How it plays", "row-title"))
            for field, title, hint in PLAY_SWITCHES:
                box = QCheckBox(title)
                box.setToolTip(hint)
                box.setAccessibleDescription(hint)
                box.setChecked(bool(style[[f for f, *_ in PLAY_SWITCHES].index(field)]))
                self.switches[field] = box
                self.body.addWidget(box)
            self.body.addWidget(label("PvE is on for new worlds: Sharever worlds are for playing together.",
                                      "small", wrap=True))
        if running:
            self.body.addWidget(label(ACCESS_RUNNING, "small", wrap=True))
        self.problem = label("", "small", wrap=True)
        self.problem.hide()
        self.body.addWidget(self.problem)
        if access.needs_password and not access.password:
            self.problem.setText("This world had a password on its last host, and passwords never leave a PC. "
                                 "Set it again so it can start.")
            self.problem.show()

    def access(self):
        password = self.password.text().strip()
        if self.world.studio:
            players = None
        else:
            players = self.players.value()
            if not self.world.studio and players == DEFAULT_LOCAL_PLAYERS:
                players = None
        if not self.switches:
            return Access(password, players, self.kept.pve, self.kept.gamma, self.kept.damage)
        return Access(password, players, *(self.switches[field].isChecked() for field, *_ in PLAY_SWITCHES))

    def accept(self):
        password = self.password.text().strip()
        if password and not valid_password(password):
            self.problem.setText(PASSWORD_RULE)
            self.problem.show()
            return
        super().accept()


WORKSHOP = "https://steamcommunity.com/sharedfiles/filedetails/?id="


def _date(timestamp):
    if timestamp is None:
        return "Unknown"
    return f"{datetime.fromtimestamp(timestamp).strftime('%d %b %Y')} ({ago(timestamp).lower()})"


def pull_text(pulling):
    """Start here's button while the latest save comes from a crew PC."""
    progress = pulling[1] if pulling else None
    return f"Getting the latest save… {int(progress * 100)}%" if progress is not None else "Getting the latest save…"


def details_lines(world, facts, access, style, mods, crew=""):
    """[(title, value)] for the Details dialog. Plain text; mods are listed separately. ``crew`` is the
    crew copy line (CrewHosting.status), "" when there is none."""
    if access is None:
        players, password = "Unknown", "Unknown"
    else:
        players = "Set in Game Studio" if world.studio else str(access.max_players or DEFAULT_LOCAL_PLAYERS)
        password = "On" if access.protected else "Off"
    lines = [
        ("Map", map_name(world.map)),
        ("Made", "On sharever.app" if world.studio else "On this PC"),
        ("Hosted on", "This PC"),
        ("Created", _date(facts.get("created"))),
        ("Last saved", _date(facts.get("saved"))),
        ("Size on disk", size_text(facts.get("size"))),
        ("Backups", str(facts.get("backups", 0))),
        ("Most players", players),
        ("Password", password),
    ]
    if style:
        lines += [("Play", "PvE (together)" if style[0] else "PvP (against each other)"),
                  ("Gamma", "Allowed" if style[1] else "Not allowed"),
                  ("Damage numbers", "Shown" if style[2] else "Hidden")]
    lines.append(("Mods", str(len(mods)) if mods else "None"))
    if crew:
        lines.append(("Crew copy", crew))
    return lines


class DetailsDialog(Dialog):
    """What there is to know about one world: where it lives, its saves, how it plays and its mods."""

    def __init__(self, parent, ctx, world, mods, style):
        super().__init__(parent, world.title, "About this world on this PC.", confirm="Close", cancel=None)
        self.setMinimumWidth(460)
        hosting = ctx.hosting
        facts = hosting.world_facts(world) if hosting is not None and hasattr(hosting, "world_facts") else {}
        try:
            access = hosting.world_access(world) if hosting is not None else None
        except ValueError:
            access = None
        listing = QFrame()
        listing.setObjectName("card")
        rows = QVBoxLayout(listing)
        rows.setContentsMargins(14, 8, 14, 8)
        rows.setSpacing(6)
        crew = getattr(ctx, "crew", None)
        try:
            crew_line = crew.status(str(uuid.UUID(hex=world.key))) if crew is not None and world.studio else ""
        except Exception:
            crew_line = ""
        for title, value in details_lines(world, facts, access, style, mods, crew_line):
            line = label(value, "small", wrap=True)
            line.setAccessibleName(f"{title}: {value}")
            rows.addLayout(row(label(title, "row-title"), None, line))
        self.body.addWidget(listing)
        if mods:
            self.body.addWidget(label("Mods, in load order", "row-title"))
            for number, name in mods[:50]:
                if not str(number).isdigit():
                    continue
                # Mod names come from Steam Workshop files: escaped, never markup.
                link = label(f'{escape(name or "Workshop item")} · <a href="{WORKSHOP}{number}">{number}</a>', "small")
                link.setTextFormat(Qt.TextFormat.RichText)
                link.setOpenExternalLinks(True)
                link.setToolTip("Open its Steam Workshop page")
                self.body.addWidget(link)
        elif not world.studio:
            self.body.addWidget(label("Worlds made on this PC run without mods. Add mods to a world in Game Studio "
                                      "on sharever.app.", "small", wrap=True))


class InviteDialog(Dialog):
    """Pick friends to invite to one of your worlds; shows who can join already and the world's privacy.

    Invited friends become players: they can join while it runs, but can't host it."""

    def __init__(self, parent, social, world):
        super().__init__(parent, f"Invite friends to {world.title}",
                         "Invited friends can join this world whenever it’s running. They play in it, but "
                         "can’t host it.", confirm="Send invites")
        self.social, self.world_id = social, web_world_id(world)
        self.members = None
        self.boxes = {}
        self.status = label("Checking who can join…", "small", wrap=True)
        self.status.setAccessibleName("Invite status")
        self.body.addWidget(self.status)
        self.privacy = label("", "small", wrap=True)
        self.privacy.hide()
        self.body.addWidget(self.privacy)
        self.current = label("", "small", wrap=True)
        self.current.hide()
        self.body.addWidget(self.current)
        self.pick_title = label("Friends to invite", "row-title")
        self.pick_title.hide()
        self.body.addWidget(self.pick_title)
        self.picks = QVBoxLayout()
        self.picks.setSpacing(6)
        self.body.addLayout(self.picks)
        self.confirm_button.setEnabled(False)
        social.changed.connect(self.fill)
        self.finished.connect(lambda *_: self.disconnect_social())
        if not social.loaded:
            social.refresh(force=True)
        social.members(self.world_id, self.members_read)
        self.fill()

    def disconnect_social(self):
        try:
            self.social.changed.disconnect(self.fill)
        except (RuntimeError, TypeError):
            pass

    def members_read(self, members, error):
        if error:
            self.status.setText(error)
            return
        self.members = members
        self.fill()

    def chosen(self):
        return [user_id for user_id, box in self.boxes.items() if box.isChecked()]

    def update_confirm(self, *_):
        count = len(self.chosen())
        self.confirm_button.setEnabled(count > 0)
        self.confirm_button.setText(f"Invite {count}" if count > 1 else "Send invite" if count else "Send invites")

    def fill(self):
        if self.members is None:
            return
        members = self.members
        self.privacy.setText(f"Who can join: {privacy_text(members.privacy)}"
                             + (f" · Crew: {members.crew_name}" if members.crew_name else ""))
        self.privacy.show()
        joined = {person.user_id for person in members.members}
        names = ", ".join(person.label + (" (can host)" if person.can_host else "") for person in members.members[:10])
        if len(members.members) > 10:
            names += f" and {len(members.members) - 10} more"
        self.current.setText(f"Already in: {names}" if names else "Nobody else is in this world yet.")
        self.current.show()
        candidates = [person for person in self.social.friends.friends if person.user_id not in joined]
        chosen = set(self.chosen())
        while self.picks.count():
            item = self.picks.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.boxes = {}
        for person in sorted(candidates, key=lambda p: p.label.casefold()):
            box = QCheckBox(f"{person.label}  {person.tag}".strip())
            box.setAccessibleName(f"Invite {person.label}")
            box.setChecked(person.user_id in chosen)
            box.toggled.connect(self.update_confirm)
            self.boxes[person.user_id] = box
            self.picks.addWidget(box)
        self.pick_title.setVisible(bool(candidates))
        if candidates:
            self.status.setText("Pick the friends to invite.")
        elif self.social.loading and not self.social.loaded:
            self.status.setText("Loading your friends…")
        elif self.social.friends.friends:
            self.status.setText("All your friends can already join this world.")
        else:
            self.status.setText("You don’t have friends on Sharever yet. Add them on the Friends page.")
        self.update_confirm()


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
        self.requested = set()   # world keys with a start request on its way to sharever.app

        # Crew worlds this PC keeps a copy of and can continue (contract 2.7).
        self.crew_card, crew_layout = card(spacing=0, margins=(18, 12, 18, 12))
        crew_layout.addWidget(label("Your crew’s worlds", "row-title"))
        crew_layout.addWidget(label("This PC keeps a copy of the latest save. When nobody hosts, start it here "
                                    "and continue right where it stopped. One PC hosts at a time.", "small", wrap=True))
        self.crew_rows = QVBoxLayout()
        self.crew_rows.setSpacing(0)
        crew_layout.addLayout(self.crew_rows)
        self.crew_card.hide()
        self.crew_signature = None
        self.crew_timer = QTimer(self)
        self.crew_timer.setInterval(500)
        self.crew_timer.timeout.connect(self.crew_tick)
        layout.addWidget(self.crew_card)

        # Every world on sharever.app, with the site's own status (contract 2.8).
        self.web_card = WebWorldsCard(ctx)
        layout.addWidget(self.web_card)

        self.deleted = []
        self.deleted_card, deleted_layout = card(spacing=0, margins=(18, 12, 18, 12))
        deleted_layout.addWidget(label("Recently deleted", "row-title"))
        deleted_layout.addWidget(label("Deleted worlds keep a backup on this PC until you remove Connect "
                                       "with its saves.", "small", wrap=True))
        self.deleted_rows = QVBoxLayout()
        self.deleted_rows.setSpacing(0)
        deleted_layout.addLayout(self.deleted_rows)
        self.deleted_card.hide()
        layout.addWidget(self.deleted_card)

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

        note = label("Worlds you create on sharever.app show up here as soon as the website sets them up on "
                     "this PC, and run here automatically while it is linked.", "small", wrap=True)
        layout.addWidget(note)
        layout.addStretch()

        self.signature = None
        self.deleted_signature = None
        if ctx.hosting is not None:
            ctx.hosting.changed.connect(self.refresh)
            ctx.hosting.completed.connect(self.completed)
        if ctx.preparation is not None:
            ctx.preparation.changed.connect(self.refresh)
        self.refresh()

    def completed(self, worlds, error, action):
        self.problem.setText(error)
        self.problem.setVisible(bool(error))
        self.deleted_signature = None
        self.refresh()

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

    def showEvent(self, event):
        super().showEvent(event)
        self.web_card.refresh(load=True)

    def refresh(self, *_):
        self.web_card.refresh()
        ctx = self.ctx
        hosting = ctx.hosting
        worlds = tuple(hosting.worlds) if hosting is not None else ()
        worlds += tuple(getattr(hosting, "web_worlds", ()) or ()) if hosting is not None else ()
        evidence = hosting.evidence if hosting is not None else None
        current = evidence.world if evidence is not None and evidence.process_running else None
        reason = self.blocked_reason()
        signature = (tuple((w.key, w.title, w.map, w.has_verified_save, w.allow_steam_family_sharing, w.studio,
                            w.managed_epoch, deleted_on_web(ctx, w)) for w in worlds),
                     current, evidence.phase if evidence else None, reason,
                     web_requests(ctx), tuple(sorted(self.requested)))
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
        self.refresh_deleted(tuple(w.key for w in worlds), reason)
        self.refresh_crew()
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

    def refresh_crew(self):
        crew = getattr(self.ctx, "crew", None)
        try:
            copies = crew.copies() if crew is not None and crew.available else []
        except Exception:   # a copy being written right now: next refresh
            copies = []
        starting = crew.starting if crew is not None else None
        pulling = getattr(crew, "pulling", None) if crew is not None else None
        signature = (tuple(copies), starting, pulling, self.ctx.hosting is not None and self.ctx.hosting.busy)
        if signature == self.crew_signature:
            return
        self.crew_signature = signature
        while self.crew_rows.count():
            item = self.crew_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for copy in copies[:10]:
            line = QWidget()
            layout = QHBoxLayout(line)
            layout.setContentsMargins(0, 10, 0, 4)
            layout.setSpacing(14)
            layout.addWidget(map_badge(copy.map, 36))
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(label(copy.title, "row-title"))
            when = saved_text(copy.saved_at)
            words.addWidget(label(" · ".join(part for part in (map_name(copy.map) if copy.map else "",
                                                                f"Your copy is {when}" if when else "Copy kept here")
                                             if part), "small"))
            layout.addLayout(words, 1)
            waiting = starting == copy.world_id
            action = button(pull_text(pulling) if waiting and pulling and pulling[0] == copy.world_id
                            else "Starting…" if waiting else "Start here",
                            lambda checked=False, c=copy: self.start_here(c), "primary", "Play")
            action.setEnabled(starting is None)
            action.setAccessibleName(f"Start {copy.title} here")
            action.setToolTip(f"Continue {copy.title} on this PC from your copy. Your crew can join as soon as it runs.")
            layout.addWidget(action)
            self.crew_rows.addWidget(line)
        self.crew_card.setVisible(bool(copies))

    def start_here(self, copy, continue_from_last=False):
        crew = getattr(self.ctx, "crew", None)
        if crew is None:
            return
        if not continue_from_last and not confirm(
                self.window(), f"Start {copy.title} here?",
                "This PC hosts it from your copy of the latest save, and your crew can join as soon as it runs. "
                "If someone else in the crew hosts it right now, sharever.app says so and nothing changes.",
                "Start here"):
            return

        def done(epoch, error, code):
            self.crew_signature = None
            if error is None:
                self.ctx.toast(f"Starting {copy.title} here", "sharever.app is getting this PC ready. "
                               "It shows up in Hosting when it runs.", "success")
            elif code == "needs_latest_save" and not continue_from_last:
                when = saved_text(copy.saved_at).removeprefix("from ") or "your copy"
                if confirm(self.window(), "Your copy isn’t the newest save",
                           f"{error} If the host’s PC has been off for a while, you can continue from your copy "
                           f"instead. Progress after {when} may be lost if the old host returns.",
                           "Continue from my copy"):
                    self.start_here(copy, continue_from_last=True)
            else:
                self.ctx.toast(f"Couldn’t start {copy.title} here", error, "error")
            self.refresh()

        crew.start_here(copy.world_id, done, continue_from_last=continue_from_last)
        self.crew_signature = None
        self.refresh_crew()
        if getattr(crew, "starting", None) is not None:
            self.crew_timer.start()

    def crew_tick(self):
        """While Start here runs (the latest save may be on its way from a crew PC), show its progress."""
        crew = getattr(self.ctx, "crew", None)
        self.refresh_crew()
        if crew is None or crew.starting is None:
            self.crew_timer.stop()

    def world_row(self, world, is_current, word, reason):
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(14)
        layout.addWidget(map_badge(world.map, 44))
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(label(world.title, "row-title"))
        details = [map_name(world.map)]
        fresh = world.studio and world.managed_epoch is None and not world.has_verified_save
        deleted = deleted_on_web(self.ctx, world)
        if deleted:
            details.append("Deleted on sharever.app")
        elif world.studio:
            details.append("From sharever.app")
        details.append("Not started yet" if fresh else "Verified save" if world.has_verified_save else "Not saved yet")
        play = play_text(self.play_style(world))
        if play:
            details.append(play)
        if world.allow_steam_family_sharing:
            details.append("Family Sharing on")
        mods = self.world_mods(world)
        if mods:
            details.append(f"{len(mods)} mod" + ("" if len(mods) == 1 else "s"))
        info = label(" · ".join(details), "small")
        if mods:
            info.setToolTip("Mods on this PC, in load order:\n" + "\n".join(
                f"{name} ({number})" if name else f"Workshop item {number}" for number, name in mods))
            info.setAccessibleDescription("Mods: " + ", ".join(name or number for number, name in mods))
        words.addWidget(info)
        layout.addLayout(words, 1)
        if is_current:
            layout.addWidget(Pill(*word), 0, Qt.AlignmentFlag.AlignVCenter)
            action = button("Open", lambda: self.ctx.open_view(HOSTING), "secondary")
            action.setToolTip("See who’s playing, saves and server details")
        elif deleted:
            layout.addWidget(Pill("Local copy", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
            action = button("Backups", lambda checked=False, w=world: self.show_backups(w), "secondary")
            action.setToolTip("This world was deleted on sharever.app. Its saves stay on this PC until you "
                              "delete it here.")
        elif world.studio:
            layout.addWidget(Pill("Not started yet" if fresh else "Stopped", "neutral"), 0,
                             Qt.AlignmentFlag.AlignVCenter)
            if web_requests(self.ctx):
                waiting = world.key in self.requested
                action = button("Starting…" if waiting else "Start",
                                lambda checked=False, w=world: self.request_start(w), "primary", "Play")
                action.setEnabled(not waiting)
                action.setToolTip(f"Start {world.title}. sharever.app sends it to the PC that hosts it, "
                                  "this one if it’s the host.")
            else:
                action = button("Start on website", lambda: self.ctx.open_web("/app/worlds"), "secondary", "External")
                action.setToolTip("Worlds from sharever.app start from the website. This PC hosts it automatically.")
        else:
            layout.addWidget(Pill("Stopped", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
            action = button("Host", lambda checked=False, w=world: self.host(w), "primary", "Play")
            action.setEnabled(not reason)
            action.setToolTip(reason or f"Start {world.title} on this PC")
        action.setAccessibleName(f"{action.text()} {world.title}")
        action.setMinimumWidth(96)
        more = button("More", None, "ghost")
        more.setAccessibleName(f"More for {world.title}")
        more.setToolTip("Invite friends, backups and delete")
        menu = QMenu(more)
        if world.studio and not deleted:
            invite = menu.addAction("Invite friends…")

            def check(action=invite, w=world):   # the link and the site can change while the list stays
                blocked = invite_blocked_reason(self.ctx, w)
                action.setEnabled(not blocked)
                action.setToolTip(blocked)

            check()
            menu.aboutToShow.connect(check)
            invite.triggered.connect(lambda checked=False, w=world: self.invite_friends(w))
            menu.addSeparator()
        if not deleted:
            locked = menu.addAction("World settings…")
            locked.setToolTip("Password, most players, PvE, gamma and damage numbers")
            locked.triggered.connect(lambda checked=False, w=world: self.edit_access(w))
        about = menu.addAction("Details…")
        about.triggered.connect(lambda checked=False, w=world: self.show_details(w))
        backups = menu.addAction("Backups…")
        backups.triggered.connect(lambda checked=False, w=world: self.show_backups(w))
        menu.addSeparator()
        delete = menu.addAction("Delete world…")
        blocked = delete_blocked_reason(self.ctx, world, is_current)
        delete.setEnabled(not blocked)
        delete.setToolTip(blocked)
        menu.setToolTipsVisible(True)
        delete.triggered.connect(lambda checked=False, w=world: self.delete_world(w))
        more.setMenu(menu)
        line.menu = menu
        layout.addWidget(more)
        layout.addWidget(action)
        return line

    def play_style(self, world):
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "play_style"):
            return None
        try:
            return hosting.play_style(world)
        except Exception:
            return None

    def show_details(self, world):
        DetailsDialog(self.window(), self.ctx, world, self.world_mods(world), self.play_style(world)).exec()

    def world_mods(self, world):
        hosting = self.ctx.hosting
        if not world.studio or hosting is None or not hasattr(hosting, "world_mods"):
            return []
        try:
            return hosting.world_mods(world)
        except Exception:
            return []

    def delete_world(self, world):
        ctx = self.ctx
        if delete_blocked_reason(ctx, world, False):
            return
        if DeleteWorldDialog(self.window(), world, deleted_on_web(ctx, world)).exec() != Dialog.DialogCode.Accepted:
            return
        self.problem.hide()
        if ctx.hosting.delete_world(world.key):
            ctx.toast(f"Deleting {world.title}", "A backup of its saves is kept on this PC.", "info")

    def bring_back(self, world):
        ctx = self.ctx
        if ctx.hosting is None or ctx.hosting.busy or ctx.hosting.active() is not False:
            return
        self.problem.hide()
        if ctx.hosting.restore_deleted(world):
            ctx.toast(f"Bringing back {world.title}", "Its newest backup is put back.", "info")

    def refresh_deleted(self, keys, reason):
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "deleted_worlds"):
            self.deleted_card.hide()
            return
        busy = bool(hosting.busy or hosting.active() is not False)
        signature = (keys, busy)
        if signature == self.deleted_signature:
            return
        self.deleted_signature = signature
        self.deleted = hosting.deleted_worlds()[:10]
        while self.deleted_rows.count():
            item = self.deleted_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for world, at, seq in self.deleted:
            line = QWidget()
            row_layout = QHBoxLayout(line)
            row_layout.setContentsMargins(0, 8, 0, 0)
            row_layout.setSpacing(12)
            row_layout.addWidget(label(f"{world.title} · {map_name(world.map)}"
                                       + ("" if seq is not None else " · no saves"), "small"), 1)
            back = button("Bring back", lambda checked=False, w=world: self.bring_back(w), "secondary")
            back.setAccessibleName(f"Bring back {world.title}")
            back.setEnabled(not busy)
            back.setToolTip("Stop the running world first." if busy else "Put this world back with its newest backup")
            row_layout.addWidget(back)
            self.deleted_rows.addWidget(line)
        self.deleted_card.setVisible(bool(self.deleted))

    def request_start(self, world):
        social = getattr(self.ctx, "social", None)
        if not web_requests(self.ctx) or world.key in self.requested:
            return
        key, title = world.key, world.title

        def done(_, error):
            self.requested.discard(key)
            if error:
                self.ctx.toast(f"Couldn’t start {title}", error, "error")
            else:
                self.ctx.toast(f"Starting {title}", "sharever.app is getting its host PC ready. "
                               "It shows up in Hosting when it runs here.", "info")
            self.refresh()

        if social.request_world(web_world_id(world), "start", done):
            self.requested.add(key)
            self.refresh()

    def invite_friends(self, world):
        social = getattr(self.ctx, "social", None)
        if invite_blocked_reason(self.ctx, world):
            return
        dialog = InviteDialog(self.window(), social, world)
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        chosen = dialog.chosen()
        names = {user_id: box.text() for user_id, box in dialog.boxes.items()}
        title = world.title

        def done(count, error):
            if error and not count:
                self.ctx.toast("Couldn’t send the invites", error, "error")
                return
            who = names.get(chosen[0], "Your friend").split("  ")[0] if count == 1 else f"{count} friends"
            self.ctx.toast(f"Invited {who} to {title}", error or "They can join whenever it’s running.",
                           "warning" if error else "success")

        social.invite(web_world_id(world), chosen, done)

    def edit_access(self, world):
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "world_access"):
            return
        try:
            access = hosting.world_access(world)
        except ValueError:
            access = Access()     # unreadable: whatever is saved now replaces it
        evidence = hosting.evidence
        running = bool(evidence is not None and evidence.process_running and evidence.world == world.key)
        style = hosting.play_style(world) if hasattr(hosting, "play_style") else None
        limit = hosting.web_max_players(world) if world.studio and hasattr(hosting, "web_max_players") else None
        dialog = AccessDialog(self.window(), world, access, running, style, limit)
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        try:
            hosting.set_world_access(world, dialog.access())
        except (OSError, ValueError):
            self.ctx.toast("Couldn’t save the settings", "Check that your drive is available and try again.",
                           "warning")
            return
        self.signature = None      # the row shows PvE and gamma
        self.refresh()
        self.ctx.toast("Saved", ACCESS_RUNNING if running else "It applies when the world starts.", "info")

    def show_backups(self, world):
        BackupsDialog(self.window(), self.ctx, world).exec()
