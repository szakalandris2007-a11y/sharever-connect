"""Worlds: every world kept on this PC, with one clear action each."""

import time
import uuid
from html import escape
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QGridLayout,     QCheckBox, QFrame, QHBoxLayout, QLineEdit, QMenu, QSpinBox, QVBoxLayout, QWidget)

from ..components import Collapsible, Dialog, Pill, button, card, confirm, divider, hint, icon, label, reveal, row
from ..pages import header, page
from .common import HOSTING, map_badge
from .mods import ModsLine, ServerLine
from .network import CrewWorldsCard
from .state import ago, map_name, size_text
from ..crew_hosting import saved_text
from .start_steps import StartSteps, current_step
from .web_worlds import STATUS_TONES, WebWorlds, host_blocked_reason, joinable, status_text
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
DELETE_WEB_TEXT = ("This world was created on sharever.app. Deleting it here removes only this PC’s copy. The "
                   "world stays on sharever.app. If it’s started on this PC again, it starts without these saves "
                   "unless "
                   "you bring them back first. To delete it for everyone, delete it on sharever.app as well.")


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
                         "Copies of this world’s saves that Connect has checked and kept on this "
                         "PC.", confirm="Close", cancel=None)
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
            restore.setToolTip(reason or "Put this copy back. Your current world is backed up first. This usually "
                                         "takes under a minute.")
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
            return "Connect is still busy with another task. Try again in a moment."
        active = hosting.active()
        if active is None:
            return "Connect is still checking whether a world is running. Try again in a few seconds."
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
            self.ctx.toast("Restoring the backup", "Your current world is backed up first. This usually takes under "
                                                   "a minute.", "info")
            self.accept()


def delete_blocked_reason(ctx, world, is_current):
    hosting = ctx.hosting
    if hosting is None:
        return "Hosting isn’t available in this build."
    if is_current:
        return "Stop this world first. A running world can’t be deleted."
    if hosting.busy:
        return "Connect is still busy with another task. Try again in a moment."
    active = hosting.active()
    if active is None:
        return "Connect is still checking whether a world is running. Try again in a few seconds."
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


def uuid_key(world_id):
    """A sharever.app world id as the key this PC files the world under (32 hex digits), or ""."""
    try:
        return uuid.UUID(str(world_id)).hex
    except (TypeError, ValueError):
        return ""


def deleted_on_web(ctx, world):
    """True when sharever.app deleted this web world; Connect keeps it as a local copy of the saves."""
    hosting = getattr(ctx, "hosting", None)
    if not world.studio or hosting is None or not hasattr(hosting, "web_deleted"):
        return False
    try:
        return hosting.web_deleted(world) is True
    except Exception:
        return False


ACCESS_TEXT = ("With a password, people who find your world in ARK’s server list can’t join without it. Share "
               "it with your friends: ARK asks for it when they join. It’s stored only on this PC and never sent to "
               "sharever.app.")
ACCESS_RUNNING = "Your world is running: the change applies the next time it starts."
PLAY_SWITCHES = (
    ("pve", "PvE: play together", "On for new worlds. When on, players can’t hurt each other, or each other’s dinos "
                                  "and bases. When off, it’s PvP."),
    ("gamma", "Allow gamma", "On for new worlds. When on, players can make dark nights and caves brighter with "
                             "ARK’s gamma command."),
    ("damage", "Show damage numbers", "On for new worlds. When on, the damage you deal floats up as numbers."),
)


def play_text(style):
    """"PvE · Gamma on" for a world's (pve, gamma, damage); "" when unknown."""
    if not style:
        return ""
    return f"{'PvE' if style[0] else 'PvP'} · Gamma {'on' if style[1] else 'off'}"


class AccessDialog(Dialog):
    """Server password and player limit for one world, kept on this PC (world_access)."""

    def __init__(self, parent, world, access, running=False, style=None, web_limit=None):
        super().__init__(parent, f"Server password and players · {world.title}", ACCESS_TEXT, confirm="Save")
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
            self.body.addWidget(label("New worlds start with all three on: Sharever worlds are for playing "
                                      "together.",
                                      "small", wrap=True))
        if running:
            self.body.addWidget(label(ACCESS_RUNNING, "small", wrap=True))
        self.problem = label("", "small", wrap=True)
        self.problem.hide()
        self.body.addWidget(self.problem)
        if access.needs_password and not access.password:
            self.problem.setText("This world had a password on its previous host, and passwords never leave "
                                 "the PC they’re set on. Set it again here so the world can start.")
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


PASSWORD_TIP = ("ARK asks for the server password when someone joins. It’s stored only on the PC that hosts "
                "the world and is never sent to sharever.app, so set it here, on the host PC. Friends who join "
                "through Connect still have to enter it in ARK.")
WEB_SECTIONS = (("Settings", "settings"), ("Mods", "mods"), ("Members", "members"), ("Backups", "backups"))


CREW_TIP = ("After every save, the PC hosting a crew world automatically sends a copy to the other crew PCs. "
            "That way any of you can press Start here and continue where it left off, even when the host PC is "
            "off. If this PC has no copy, Connect first fetches the newest save from a crew PC that’s online, "
            "which usually takes a minute or two.")


def crew_line(ctx, world_id):
    """A row's line about crew copies of the latest save, with a "?", or None when crew hosting is off."""
    crew = getattr(ctx, "crew", None)
    if crew is None or not getattr(crew, "available", False) or not world_id:
        return None
    try:
        text = crew.status(str(world_id).lower())
    except Exception:   # a copy being written right now: the next refresh shows it
        return None
    if not text:
        return None
    ok = not text.startswith("No copy")
    line = QHBoxLayout()
    line.setSpacing(6)
    words = label(("✓ " if ok else "") + text, "small")
    words.setAccessibleName(text)
    line.addWidget(words)
    line.addWidget(hint(CREW_TIP))
    line.addStretch()
    return line


def facts_grid(lines):
    """Two quiet columns of (title, value): the read-only facts in a world's details."""
    grid = QGridLayout()
    grid.setHorizontalSpacing(18)
    grid.setVerticalSpacing(4)
    for index, (title, value) in enumerate(lines):
        name = label(title, "small")
        value_label = label(value or "—", "body")
        value_label.setAccessibleName(f"{title}: {value}")
        grid.addWidget(name, index // 2, (index % 2) * 2)
        grid.addWidget(value_label, index // 2, (index % 2) * 2 + 1)
    grid.setColumnStretch(1, 1)
    grid.setColumnStretch(3, 1)
    return grid


def web_links(ctx, world_id):
    """"Manage on sharever.app": Settings · Mods · Members · Backups, each straight to its section."""
    links = QHBoxLayout()
    links.setSpacing(14)
    links.addWidget(label("On sharever.app:", "small"))
    for text, section in WEB_SECTIONS:
        link = button(text, lambda checked=False, s=section: ctx.open_web(web_path(world_id, s)), "link", "External")
        link.setAccessibleName(f"{text} on sharever.app")
        links.addWidget(link)
    links.addStretch()
    return links


def web_path(world_id, section=""):
    """The world's page on sharever.app (``section``: settings, mods, members, privacy, backups...)."""
    return f"/app/worlds/{world_id}" + (f"#{section}" if section else "") if world_id else "/app/worlds"


START_PATIENCE_S = 120   # how long Worlds keeps showing a start that sharever.app hasn't sent here yet


class WorldsView(QWidget):
    """One list: the worlds this PC keeps and every world on sharever.app, each with one clear action.

    Connect is the channel: start, stop, host and join here. Making and changing worlds happens on
    sharever.app, one click away."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        _, _, actions = header(layout, "Worlds", "Start, stop and join your worlds here. Create and edit them "
                                                 "on sharever.app.")
        self.web = WebWorlds(ctx, self)
        self.web.changed.connect(self.web_changed)
        self.mod_lines = {}   # Sharever world id -> ModsLine under its row
        if getattr(ctx, "client_mods", None) is not None:
            ctx.client_mods.changed.connect(self.refresh_mods)
        self.reload = button("Refresh", self.web.load, "ghost", "Refresh")
        self.reload.setToolTip("Read the list from sharever.app again")
        actions.addWidget(self.reload)
        self.manage = button("Manage on sharever.app", lambda: ctx.open_web("/app/worlds"), "secondary", "External")
        self.manage.setToolTip("Create worlds and change their settings, members and backups on sharever.app. "
                               "Your changes show up here right away.")
        actions.addWidget(self.manage)

        self.problem = label("", "error", wrap=True)
        self.problem.hide()
        layout.addWidget(self.problem)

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
        files_layout.addLayout(files_row)
        layout.addWidget(self.files)

        self.steps = StartSteps()
        layout.addWidget(self.steps.widget)
        self.steps_timer = QTimer(self)
        self.steps_timer.setInterval(1000)
        self.steps_timer.timeout.connect(self.steps.tick)
        self.list_card, self.list_layout = card(spacing=0, margins=(0, 0, 0, 0))
        layout.addWidget(self.list_card)
        self.web_note = label("", "small", wrap=True)
        self.web_note.setContentsMargins(4, 0, 4, 0)
        self.web_note.hide()
        layout.addWidget(self.web_note)
        self.requested = set()   # world keys with a start request on its way to sharever.app
        self.expanded = set()    # rows whose details are open: kept open when the list redraws

        # Crew worlds this PC keeps a copy of (contract 2.7). With the sharever.app list (2.8) they are
        # rows of the one list; on an older site they keep their own card.
        self.crew_card, crew_layout = card(spacing=0, margins=(18, 12, 18, 12))
        crew_layout.addWidget(label("Your crew’s worlds", "row-title"))
        crew_layout.addWidget(label("This PC keeps a copy of each world’s latest save. When nobody is "
                                    "hosting, you can start it here and continue where it left off. Only one "
                                    "PC hosts a world at a time.", "small", wrap=True))
        self.crew_rows = QVBoxLayout()
        self.crew_rows.setSpacing(0)
        crew_layout.addLayout(self.crew_rows)
        self.crew_card.hide()
        self.crew_signature = None
        self.crew_timer = QTimer(self)
        self.crew_timer.setInterval(500)
        self.crew_timer.timeout.connect(self.crew_tick)
        layout.addWidget(self.crew_card)

        self.empty, empty_layout = card(spacing=8, margins=(26, 26, 26, 26))
        mark = label("", "body")
        mark.setPixmap(icon("Worlds", "accent", 26).pixmap(26, 26))
        empty_layout.addWidget(mark)
        empty_layout.addWidget(label("No worlds yet", "section"))
        self.empty_text = label("", "muted", wrap=True)
        empty_layout.addWidget(self.empty_text)
        empty_layout.addWidget(button("Make one on sharever.app", lambda: ctx.open_web("/app/worlds/new"),
                                      "link", "External"), 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.empty)

        self.friends = None
        if ctx.hosting is not None:
            self.friends = CrewWorldsCard(ctx, "Friends’ worlds")
            layout.addWidget(self.friends)

        self.deleted = []
        deleted_body = QWidget()
        deleted_layout = QVBoxLayout(deleted_body)
        deleted_layout.setSpacing(0)
        deleted_layout.addWidget(label("A backup of each deleted world stays on this PC until you uninstall "
                                       "Connect and choose to delete its saves.", "small", wrap=True))
        self.deleted_rows = QVBoxLayout()
        self.deleted_rows.setSpacing(0)
        deleted_layout.addLayout(self.deleted_rows)
        self.deleted_card = Collapsible("Recently deleted", deleted_body)
        self.deleted_card.hide()
        layout.addWidget(self.deleted_card)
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
            return "Wait for the server files to finish downloading (usually 10–15 minutes)."
        if not ctx.preparation.ready:
            return "Download the server files first."
        if ctx.hosting.busy:
            return "Connect is still busy with another task. Try again in a moment."
        active = ctx.hosting.active()
        if active is None:
            return "Connect is still checking whether a world is running. Try again in a few seconds."
        if active:
            return "Stop the running world first. One world can run at a time."
        return ""

    def host(self, world):
        ctx = self.ctx
        if self.blocked_reason():
            return
        self.problem.hide()
        if ctx.hosting.start(world.key, None, allow_steam_family_sharing=world.allow_steam_family_sharing):
            ctx.open_view(HOSTING)

    def showEvent(self, event):
        super().showEvent(event)
        self.web.refresh(load=True)
        self.refresh()

    def web_changed(self):
        self.signature = None
        self.refresh()

    def refresh_steps(self):
        """The start card: from the click on Start until friends can join (views.start_steps)."""
        hosting = self.ctx.hosting
        started = self.web.started_here
        recent = started is not None and time.monotonic() - started[1] < START_PATIENCE_S
        phase = getattr(getattr(getattr(hosting, "evidence", None), "phase", None), "name", "")
        if phase in ("READY", "PLAYING", "ATTENTION", "CRASHED"):
            self.web.started_here = None
            recent = False
        state = current_step(self.ctx, requested=recent or bool(self.web.starting))
        name = started[0] if started is not None else ""
        if not name and hosting is not None and getattr(hosting, "evidence", None) is not None:
            world = hosting.engine.worlds.get(hosting.evidence.world) if hasattr(hosting, "engine") else None
            name = getattr(world, "title", "") if world is not None else ""
        self.steps.set(f"Starting {name}" if name else "Starting your world", state)
        if state is None:
            self.steps_timer.stop()
        elif not self.steps_timer.isActive():
            self.steps_timer.start()

    def web_rows(self, local_keys):
        """sharever.app worlds this PC doesn't keep, in the site's order."""
        if not self.web.available:
            return ()
        return tuple(world for world in self.web.worlds
                     if uuid_key(world.get("worldId")) not in local_keys)

    def refresh(self, *_):
        ctx = self.ctx
        hosting = ctx.hosting
        self.refresh_steps()
        worlds = tuple(hosting.worlds) if hosting is not None else ()
        worlds += tuple(getattr(hosting, "web_worlds", ()) or ()) if hosting is not None else ()
        web_rows = self.web_rows({world.key for world in worlds})
        evidence = hosting.evidence if hosting is not None else None
        current = evidence.world if evidence is not None and evidence.process_running else None
        reason = self.blocked_reason()
        crew = getattr(ctx, "crew", None)
        pulling = getattr(crew, "pulling", None) if crew is not None else None
        web = self.web.available
        signature = (tuple((w.key, w.title, w.map, w.has_verified_save, w.allow_steam_family_sharing, w.studio,
                            w.managed_epoch, deleted_on_web(ctx, w)) for w in worlds),
                     current, evidence.phase if evidence else None, reason,
                     web_requests(ctx), tuple(sorted(self.requested)), web, repr(self.web.worlds),
                     tuple(sorted(self.web.starting)), pulling, host_blocked_reason(ctx) if web else "",
                     self.joinable_signature(web))
        prep = ctx.preparation
        self.reload.setVisible(web)
        self.reload.setEnabled(not self.web.loading)
        self.web_note.setText(self.web.error)
        self.web_note.setVisible(web and bool(self.web.error))
        if prep is not None:
            if prep.busy:
                self.files_text.setText("Downloading ARK server files…")
                self.files_action.setText("View progress")
            else:
                self.files_text.setText("To host, download the ARK server files once: about 40 GB, usually 10–15 minutes.")
                self.files_action.setText("Get this PC ready")
            self.files.setVisible(not prep.ready or prep.busy)
        else:
            self.files.hide()
        self.empty_text.setText(
            "Create a world on sharever.app. It shows up here, ready to start."
            if prep is None or prep.ready else
            "Download the ARK server files first (about 40 GB). Then start a world and invite your friends.")
        if self.friends is not None:
            # With the sharever.app list loaded, every crew world is already a row above: one list, not two.
            self.friends.setVisible(not self.web.available)
            self.friends.refresh()
            if self.web.available and self.isVisible():
                self.friends.ask()   # the rows' Join buttons need the joinable list too
        shown = bool(worlds or web_rows)
        self.list_card.setVisible(shown)
        self.empty.setVisible(not shown and not self.web.loading)
        self.refresh_deleted(tuple(w.key for w in worlds), reason)
        self.refresh_crew()
        mods = getattr(ctx, "client_mods", None)
        if mods is not None and web:
            # Worlds this PC keeps or hosts: their server mods can be fetched before the first Start.
            hosted = {web_world_id(w) for w in worlds if w.studio and web_world_id(w)}
            hosted |= {w.get("worldId") for w in self.web.worlds if w.get("hostIsThisDevice")}
            mods.track([(w.get("worldId"), w.get("name") or "This world") for w in self.web.worlds
                        if (w.get("modsCount") or 0) > 0], hosted)
        if signature == self.signature:
            return
        self.signature = signature
        self.mod_lines = {}
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        word = ctx.view.status()[:2] if ctx.view is not None else ("Stopped", "neutral")
        summaries = self.web.by_id() if web else {}
        lines = [self.world_row(world, world.key == current, word, reason,
                                summaries.get(web_world_id(world) or "")) for world in worlds]
        lines += [self.web_row(world) for world in web_rows]
        for index, line in enumerate(lines):
            if index:
                self.list_layout.addWidget(divider())
            self.list_layout.addWidget(line)

    def refresh_mods(self):
        for line in self.mod_lines.values():
            line.refresh()

    def mods_line(self, world_id, name, hosted=False):
        """The mods lines under a world's row (hidden until its mods are known): playing here, and with
        ``hosted``, the server's mods too."""
        if not world_id or getattr(self.ctx, "client_mods", None) is None:
            return None
        holder = QWidget()
        lines = QVBoxLayout(holder)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(2)
        line = ModsLine(self.ctx, world_id, name)
        lines.addWidget(line)
        self.mod_lines[world_id] = line
        if hosted:
            server = ServerLine(self.ctx, world_id, name)
            lines.addWidget(server)
            self.mod_lines[("server", world_id)] = server
        return holder

    def joinable_signature(self, web):
        """Which listed worlds can be joined right now, and whether a join is already on its way."""
        if not web:
            return ()
        running = [w.get("worldId") for w in self.web.worlds
                   if w.get("status") == "running" and not w.get("hostIsThisDevice")]
        return (tuple(bool(joinable(self.ctx, world_id)) for world_id in running),
                bool(getattr(self.ctx.hosting, "joining", False)))

    def refresh_crew(self):
        crew = getattr(self.ctx, "crew", None)
        try:
            copies = crew.copies() if crew is not None and crew.available and not self.web.available else []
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
            action.setToolTip(f"Continue {copy.title} on this PC from your copy. Your crew can join as soon as it’s running.")
            layout.addWidget(action)
            self.crew_rows.addWidget(line)
        self.crew_card.setVisible(bool(copies))

    def start_here(self, copy, continue_from_last=False):
        crew = getattr(self.ctx, "crew", None)
        if crew is None:
            return
        if not continue_from_last and not confirm(
                self.window(), f"Start {copy.title} here?",
                "This PC will host it from your copy of the latest save, and your crew can join as soon as "
                "it’s running. If someone in your crew is already hosting it, sharever.app tells you and nothing "
                "changes.",
                "Start here"):
            return

        def done(epoch, error, code):
            self.crew_signature = None
            if error is None:
                self.ctx.toast(f"Starting {copy.title} here", "sharever.app is getting this PC ready. You’ll "
                               "see it on Hosting once it’s running.", "success")
            elif code == "needs_latest_save" and not continue_from_last:
                when = saved_text(copy.saved_at).removeprefix("from ") or "your copy"
                if confirm(self.window(), "Your copy isn’t the newest save",
                           f"{error} If the host’s PC has been off for a while, you can continue from your copy "
                           f"instead. Progress after {when} may be lost if the old host comes back online.",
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
        self.signature = None
        self.refresh()
        if crew is None or crew.starting is None:
            self.crew_timer.stop()

    def web_button(self, summary):
        """Start / Stop for a world on sharever.app, with the crew pull's progress on it."""
        action = self.web.play_button(summary)
        if action is None:
            return None
        crew = getattr(self.ctx, "crew", None)
        pulling = getattr(crew, "pulling", None) if crew is not None else None
        world_id = str(summary.get("worldId") or "").lower()
        if pulling and str(pulling[0]).lower() == world_id and world_id in self.web.starting:
            action.setText(pull_text(pulling))
        if world_id in self.web.starting and crew is not None and getattr(crew, "starting", None):
            self.crew_timer.start()
        return action

    def expandable(self, key, line, layout, build):
        """``line`` with a Details toggle; ``build(panel_layout)`` fills the details the first time they open."""
        holder = QWidget()
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(line)
        panel = QWidget()
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(76, 0, 18, 14)
        panel_layout.setSpacing(10)
        outer.addWidget(panel)
        toggle = button("", None, "ghost", "Expand")
        toggle.setCheckable(True)
        toggle.setToolTip("Details")
        toggle.setAccessibleName("Details")
        more = line.menu.parent() if getattr(line, "menu", None) is not None else None
        at = layout.indexOf(more) if more is not None else -1
        layout.insertWidget(at if at >= 0 else layout.count(), toggle)
        built = []

        def show(open_, animate=True):
            if open_ and not built:
                build(panel_layout)
                built.append(True)
            toggle.setIcon(icon("Collapse" if open_ else "Expand", "secondary", 16))
            (self.expanded.add if open_ else self.expanded.discard)(key)
            reveal(panel, open_, animate)

        toggle.toggled.connect(show)
        opened = key in self.expanded
        reveal(panel, False, False)
        if opened:
            toggle.blockSignals(True)
            toggle.setChecked(True)
            toggle.blockSignals(False)
            show(True, animate=False)
        holder.details = toggle
        holder.menu = getattr(line, "menu", None)
        return holder

    def web_details(self, world, panel):
        facts = [("Status", status_text(world)), ("Map", map_name(world.get("mapId") or "")),
                 ("You are", (world.get("role") or "").capitalize()), ("Crew", world.get("crewName") or ""),
                 ("Host", world.get("hostName") or ""),
                 ("Mods", str(world.get("modsCount") or 0)),
                 ("Most players", str(world.get("maxPlayers") or "") if world.get("maxPlayers") else "Game default"),
                 ("Password", "Yes" if world.get("passwordProtected") else "No")]
        panel.addLayout(facts_grid(facts))
        panel.addLayout(web_links(self.ctx, world.get("worldId")))

    def local_details(self, world, panel):
        hosting = self.ctx.hosting
        facts = hosting.world_facts(world) if hosting is not None and hasattr(hosting, "world_facts") else {}
        try:
            access = hosting.world_access(world) if hosting is not None and hasattr(hosting, "world_access") else None
        except ValueError:
            access = None
        mods = self.world_mods(world)
        lines = [item for item in details_lines(world, facts, access, self.play_style(world), mods)
                 if item[0] not in ("Hosted on", "Made")]
        panel.addLayout(facts_grid(lines))
        actions = QHBoxLayout()
        actions.setSpacing(10)
        if not deleted_on_web(self.ctx, world):
            password = button("Server password and players…", lambda checked=False, w=world: self.edit_access(w),
                              "secondary", "Key")
            actions.addWidget(password)
            actions.addWidget(hint(PASSWORD_TIP))
        backups = button("Backups…", lambda checked=False, w=world: self.show_backups(w), "ghost")
        actions.addWidget(backups)
        if mods:
            actions.addWidget(button("Mods…", lambda checked=False, w=world: self.show_details(w), "ghost"))
        actions.addStretch()
        panel.addLayout(actions)
        if world.studio and not deleted_on_web(self.ctx, world):
            panel.addLayout(web_links(self.ctx, web_world_id(world)))

    def web_row(self, world):
        """A sharever.app world this PC doesn't keep: the site's status and its Start."""
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(14)
        layout.addWidget(map_badge(world.get("mapId") or "", 44))
        words = QVBoxLayout()
        words.setSpacing(3)
        name = world.get("name") or "World"
        words.addWidget(label(name, "row-title"))
        details = [map_name(world.get("mapId") or "")]
        if world.get("crewName"):
            details.append(f"Crew: {world['crewName']}")
        words.addWidget(label(" · ".join(part for part in details if part), "small", wrap=True))
        copies = crew_line(self.ctx, world.get("worldId")) if world.get("crewName") else None
        if copies is not None:
            words.addLayout(copies)
        mods = self.mods_line(world.get("worldId"), name, bool(world.get("hostIsThisDevice")))
        if mods is not None:
            words.addWidget(mods)
        layout.addLayout(words, 1)
        status = world.get("status") or ""
        layout.addWidget(Pill(status_text(world), STATUS_TONES.get(status, "neutral")), 0, Qt.AlignmentFlag.AlignVCenter)
        more = button("More", None, "ghost")
        more.setAccessibleName(f"More for {name}")
        menu = QMenu(more)
        menu.addAction("Manage on sharever.app").triggered.connect(
            lambda checked=False, w=world: self.ctx.open_web(web_path(w.get("worldId"))))
        if self.web.can_stop(world) and not world.get("hostIsThisDevice"):
            menu.addAction(f"Stop {name}…").triggered.connect(lambda checked=False, w=world: self.web.stop(w))
        more.setMenu(menu)
        line.menu = menu
        layout.addWidget(more)
        action = self.web_button(world)
        if action is not None:
            action.setMinimumWidth(96)
            layout.addWidget(action)
        line.setAccessibleName(f"{name}, {status_text(world)}")
        return self.expandable(("web", world.get("worldId")), line, layout,
                               lambda panel, w=world: self.web_details(w, panel))

    def world_row(self, world, is_current, word, reason, summary=None):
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
        details.append("Not started yet" if fresh else "Saved" if world.has_verified_save else "Not saved yet")
        play = play_text(self.play_style(world))
        if play:
            details.append(play)
        if world.allow_steam_family_sharing:
            details.append("Steam Family Sharing on")
        mods = self.world_mods(world)
        if mods:
            details.append(f"{len(mods)} mod" + ("" if len(mods) == 1 else "s"))
        info = label(" · ".join(details), "small", wrap=True)   # wraps in a narrow window
        if mods:
            info.setToolTip("Mods on this PC, in load order:\n" + "\n".join(
                f"{name} ({number})" if name else f"Workshop item {number}" for number, name in mods))
            info.setAccessibleDescription("Mods: " + ", ".join(name or number for number, name in mods))
        words.addWidget(info)
        copies = crew_line(self.ctx, web_world_id(world)) if world.studio else None
        if copies is not None:
            words.addLayout(copies)
        mods_line = self.mods_line(web_world_id(world), world.title, True) if world.studio else None
        if mods_line is not None:
            words.addWidget(mods_line)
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
        elif world.studio and summary is not None:
            status = summary.get("status") or ""
            layout.addWidget(Pill(status_text(summary), STATUS_TONES.get(status, "neutral")), 0,
                             Qt.AlignmentFlag.AlignVCenter)
            action = self.web_button(summary)
        elif world.studio:
            layout.addWidget(Pill("Not started yet" if fresh else "Stopped", "neutral"), 0,
                             Qt.AlignmentFlag.AlignVCenter)
            if web_requests(self.ctx):
                waiting = world.key in self.requested
                action = button("Starting…" if waiting else "Start",
                                lambda checked=False, w=world: self.request_start(w), "primary", "Play")
                action.setEnabled(not waiting)
                action.setProperty("web", True)
                action.setToolTip(f"Start {world.title}. sharever.app starts it on its host PC, which may be "
                                  "this one.")
            else:
                page = web_path(web_world_id(world)) if web_world_id(world) else "/app/worlds"
                action = button("Start on website", lambda checked=False, p=page: self.ctx.open_web(p), "secondary",
                                "External")
                action.setToolTip("Worlds from sharever.app are started from the website. If this PC is the "
                                  "host, the world starts here automatically.")
        else:
            layout.addWidget(Pill("Stopped", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
            action = button("Start", lambda checked=False, w=world: self.host(w), "primary", "Play")
            action.setEnabled(not reason)
            action.setToolTip(reason or f"Start {world.title} on this PC")
        more = button("More", None, "ghost")
        more.setAccessibleName(f"More for {world.title}")
        more.setToolTip("Backups, the server password, and removing the world from this PC")
        menu = QMenu(more)
        backups = menu.addAction("Backups…")
        backups.triggered.connect(lambda checked=False, w=world: self.show_backups(w))
        if not deleted:
            locked = menu.addAction("Server password and players…")
            locked.setToolTip("Set a server password and the player limit. Both are stored on this PC.")
            locked.triggered.connect(lambda checked=False, w=world: self.edit_access(w))
        if world.studio and not deleted:
            menu.addAction("Manage on sharever.app").triggered.connect(
                lambda checked=False, w=world: self.ctx.open_web(web_path(web_world_id(w))))
        menu.addSeparator()
        delete = menu.addAction("Remove from this PC…")
        blocked = delete_blocked_reason(self.ctx, world, is_current)
        delete.setEnabled(not blocked)
        delete.setToolTip(blocked)
        menu.setToolTipsVisible(True)
        delete.triggered.connect(lambda checked=False, w=world: self.delete_world(w))
        more.setMenu(menu)
        line.menu = menu
        layout.addWidget(more)
        if action is not None:
            action.setAccessibleName(f"{action.text()} {world.title}")
            action.setMinimumWidth(96)
            layout.addWidget(action)
        return self.expandable(("local", world.key), line, layout,
                               lambda panel, w=world: self.local_details(w, panel))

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
            ctx.toast(f"Bringing back {world.title}", "Connect puts back its newest backup. This usually takes "
                                                      "under a minute.", "info")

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
                self.ctx.toast(f"Starting {title}", "sharever.app is getting its host PC ready. If that’s this "
                               "PC, you’ll see it on Hosting once it’s running.", "info")
            self.refresh()

        if social.request_world(web_world_id(world), "start", done):
            self.requested.add(key)
            self.refresh()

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
        self.ctx.toast("Saved", ACCESS_RUNNING if running else "The change applies the next time the world "
                                                               "starts.", "info")

    def show_backups(self, world):
        BackupsDialog(self.window(), self.ctx, world).exec()
