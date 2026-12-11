"""Worlds: every world kept on this PC, with one clear action each."""

import time
import uuid
from html import escape
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QGridLayout, QCheckBox, QFrame, QHBoxLayout, QLineEdit, QMenu, QSpinBox, QVBoxLayout, QWidget)

from ..ark_worlds import World
from ..components import (Collapsible, Dialog, Pill, button, card, confirm, divider, hint, hinted, icon, label,
                          link_line, repolish, reveal, row, Skeleton)
from ..pages import header, page
from .common import HOSTING, map_badge
from .mods import ModsLine, ServerLine
from .network import CrewWorldsCard
from .state import ago, map_name, size_text
from ..crew_hosting import NO_CREW_COPY, NO_CREW_COPY_TIP, saved_text
from ..words import pc_words
from .start_steps import (STOP_STARTING, StartBlocked, StartSteps, StepHistory, can_stop_start, current_step,
                          named_reason)
from .ready_host import STEPS as READY_STEPS, TOTAL_TEXT as READY_TOTAL, ReadyToHost
from .web_worlds import (FOCUS_GAP, STATUS_TONES, WebWorlds, host_blocked_reason, joinable, last_start_failure_text,
                         pill_text, role_text, start_lock, step_line,
                         status_text)
from ..world_access import DEFAULT_LOCAL_PLAYERS, MAX_PLAYERS, PASSWORD_RULE, Access, valid_password

REASONS = {
    "manual": "Saved by you",
    "automatic": "Automatic",
    "autosave": "ARK autosave",
    "pre-stop": "When the world stopped",
    "pre-restore": "Before a restore",
    "pre-delete": "When the world was deleted",
    "handoff": "Came from another PC",
    "pre-import": "This PC’s save before another one came in",
    "fork": "Played here after another PC took over (kept here only)",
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




# The Worlds filter (0.4.8 feedback): which worlds a row belongs to, from sharever.app's own fields.
GROUPS = (("all", "All"), ("yours", "Your worlds"), ("crew", "Crew worlds"), ("friends", "Friends’ worlds"))


def world_group(summary):
    """"yours" (you own it, or it lives only on this PC), "crew" (a crew world of someone else) or "friends"
    (a friend invited you or shares it)."""
    if not isinstance(summary, dict) or summary.get("role") == "owner":
        return "yours"
    if summary.get("privacy") == "crew" or summary.get("crewId") or summary.get("crewName"):
        return "crew"
    return "friends"

def failure_resolved(failure, worlds):
    """True when a failed start's card has nothing left to say: the world is gone from sharever.app, or it
    runs now (on any PC). The card goes by itself then (0.4.8: it stayed after the world had moved on)."""
    wanted = str((failure.get("world") or {}).get("worldId") or failure.get("worldId") or "").lower()
    if not wanted:
        return False
    for world in worlds or ():
        if str(world.get("worldId") or "").lower() == wanted:
            return world.get("status") in ("running", "starting") and world is not failure.get("world")
    return bool(worlds)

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
        # 0.4.9: how much room they take, and a way to make it less.
        total = sum(item.size_bytes for item in items)
        tools = QHBoxLayout()
        tools.setSpacing(10)
        self.total = label(f"{len(items)} backup{'' if len(items) == 1 else 's'} · {size_text(total) or '0 MB'} on "
                           "this PC" if items else "", "small")
        tools.addWidget(self.total, 1)
        self.tidy = button("Clean up old backups", self.clean_up, "ghost")
        self.tidy.setToolTip("Keeps the newest backup, the newest of each kind and the newest automatic ones; "
                             "removes the rest from this PC.")
        self.tidy.setVisible(len(items) > 1)
        self.tidy.setEnabled(hosting is not None and not hosting.busy)
        tools.addWidget(self.tidy, 0)
        self.body.addLayout(tools)
        self.body.addWidget(listing)
        self.reason = label(reason, "small", wrap=True)
        self.reason.setVisible(bool(reason and items))
        self.body.addWidget(self.reason)

    def clean_up(self):
        hosting = self.ctx.hosting
        if hosting is None or not confirm(
                self, "Clean up old backups?",
                f"Connect keeps the newest backup of {self.world.title}, the newest one of each kind and the newest "
                "automatic ones, and removes the other backups from this PC. The world itself doesn’t change.",
                "Clean up"):
            return
        if hosting.tidy_backups(self.world.key):
            self.accept()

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


ACCESS_TEXT = ("Only people you invite can reach this world. The password is an extra lock: ARK asks for it when "
               "your friends join. It’s stored only on this PC and never sent to sharever.app.")
ACCESS_RUNNING = "Your world is running: the change applies the next time it starts."
ACCESS_CREW_TEXT = ("Only people you invite can reach this world. The password is an extra lock: ARK asks for it "
                    "when your friends join. The owner sets it, and it goes to your crew’s PCs with the world’s "
                    "saves, encrypted on the way. It’s never sent to sharever.app.")
OWNER_SETS_PASSWORD = ("Only the world’s owner can change the server password. It comes to this PC with the world’s "
                       "saves.")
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

    def __init__(self, parent, world, access, running=False, style=None, web_limit=None, owner=True):
        super().__init__(parent, f"Server password and players · {world.title}",
                         ACCESS_TEXT if not world.studio else ACCESS_CREW_TEXT, confirm="Save")
        self.world = world
        self.kept = access
        # A crew world's password is its owner's to set. Someone else only fills in one that didn't arrive.
        self.password_editable = owner or (access.needs_password and not access.password)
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
        if self.password_editable:
            self.body.addWidget(label(PASSWORD_RULE + " Leave it empty for no password.", "small", wrap=True))
        else:
            self.password.setReadOnly(True)
            self.password.setEnabled(False)
            self.password.setToolTip(OWNER_SETS_PASSWORD)
            self.body.addWidget(label("Set by the owner. " + OWNER_SETS_PASSWORD, "small", wrap=True))
        self.players = QSpinBox()
        self.players.setRange(*MAX_PLAYERS)
        self.players.setAccessibleName("Most players at once")
        self.body.addWidget(label("Most players at once", "row-title"))
        if world.studio:
            # The world's settings on sharever.app own it, so the website and the server always agree.
            if web_limit:
                value = label(f"{web_limit} players", "body")
                value.setAccessibleName(f"Most players at once: {web_limit}")
                self.body.addWidget(value)
            self.body.addWidget(label("Change it in the world’s settings on sharever.app." if web_limit else
                                      "Set in the world’s settings on sharever.app. It shows here after the "
                                      "world’s first start.", "small", wrap=True))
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
            self.problem.setText("This world had a password on its previous host, and it didn’t come along (that "
                                 "PC runs an older Connect). Enter it here so the world can start: ask the owner "
                                 "for it.")
            self.problem.show()

    def access(self):
        password = self.password.text().strip() if self.password_editable else self.kept.password
        set_at = self.kept.password_set_at
        if password != self.kept.password:
            set_at = time.time()      # the newest password wins wherever the world goes next
        if self.world.studio:
            players = None
        else:
            players = self.players.value()
            if not self.world.studio and players == DEFAULT_LOCAL_PLAYERS:
                players = None
        if not self.switches:
            return Access(password, players, self.kept.pve, self.kept.gamma, self.kept.damage,
                          password_set_at=set_at)
        return Access(password, players, *(self.switches[field].isChecked() for field, *_ in PLAY_SWITCHES),
                      password_set_at=set_at)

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
    """Start here's button while the latest save comes from a crew PC: short, so the row never overflows.
    The save line under the world's name says where it comes from."""
    progress = pulling[1] if pulling else None
    return f"Getting save… {int(progress * 100)}%" if progress is not None else "Getting save…"


def pull_tip(host):
    where = f"{host}’s PC" if host else "a crew PC"
    return (f"Connect is copying the newest save of this world from {where}. It checks the save, then starts the "
            "world here.")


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
    if getattr(world, "allow_steam_family_sharing", False):
        lines.append(("Steam Family Sharing", "On"))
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
            line = label(value, "small", wrap=len(value) > 36)   # short facts stay on one line
            line.setAccessibleName(f"{title}: {value}")
            rows.addLayout(row(label(title, "row-title"), None, line))
        self.body.addWidget(listing)
        if mods:
            self.body.addWidget(label("Mods, in load order", "row-title"))
            mod_links(self.body, mods)
        elif not world.studio:
            self.body.addWidget(label("Worlds made on this PC run without mods. Add mods to a world in Game Studio "
                                      "on sharever.app.", "small", wrap=True))


def mod_links(layout, mods):
    """One line per mod, in load order, each linking to its Steam Workshop page."""
    for number, name in mods[:50]:
        if not str(number).isdigit():
            continue
        # Mod names come from Steam Workshop files: escaped, never markup.
        link = label(f'{escape(name or "Workshop item")} · <a href="{WORKSHOP}{number}">{number}</a>', "small")
        link.setTextFormat(Qt.TextFormat.RichText)
        link.setOpenExternalLinks(True)
        link.setToolTip("Open its Steam Workshop page")
        layout.addWidget(link)


class ModsDialog(Dialog):
    """The mods a world runs with, in load order."""

    def __init__(self, parent, world, mods):
        count = sum(1 for number, _ in mods if str(number).isdigit())
        super().__init__(parent, f"Mods · {world.title}",
                         f"This world runs with {count} mod{'s' if count != 1 else ''}, loaded in this order. Change "
                         "them on sharever.app.", confirm="Close", cancel=None)
        self.setMinimumWidth(420)
        mod_links(self.body, mods)


PASSWORD_TIP = ("ARK asks for the server password when someone joins. It’s kept encrypted on this PC and never "
                "sent to sharever.app. For a crew world only the owner can change it, and it goes to the crew’s "
                "PCs with the world’s saves. Friends who join through Connect still have to enter it in ARK.")
WEB_SECTIONS = (("Settings", "settings"), ("Mods", "mods"), ("Members", "members"), ("Backups", "backups"))


CREW_TIP = ("After every save, the PC hosting a crew world automatically sends a copy to the other crew PCs. "
            "That way any of you can press Start here and continue where it left off, even when the host PC is "
            "off. If this PC has no copy, Connect first fetches the newest save from a crew PC that’s online, "
            "which usually takes a minute or two.")


ROW_GAP = 24        # between a row's words and its controls
ACTION_WIDTH = 120  # Start, Start here and Open are as wide, so the rows' controls line up

SAVE_COPIES_TIP = "Open Save copies: where this world’s newest save is, and every step of getting it to your crew."


def elsewhere_save_text(text, host):
    """While another PC runs the world, this PC's "Saved 14 h ago · crew has a copy ✓" is about the last Save
    and stop here, not the live world (0.4.9): say so."""
    if not text.startswith("Saved"):
        return text
    when = text.split(" · ", 1)[0][len("Saved"):].strip()
    where = pc_words(host) if host else "another PC"
    return f"Last Save and stop here {when}".rstrip() + f" · now running on {where}"


def crew_line(ctx, world_id, details=None, running_on=None):
    """A row's line about crew copies of the latest save, or None when crew hosting is off.

    With ``details`` (opens the Save copies panel) the line itself opens it: a chevron after the words, and
    the panel explains the rest. Without, a "?" after the words explains it."""
    crew = getattr(ctx, "crew", None)
    if crew is None or not getattr(crew, "available", False) or not world_id:
        return None
    try:
        text = crew.status(str(world_id).lower())
    except Exception:   # a copy being written right now: the next refresh shows it
        return None
    if not text:
        return None
    if running_on is not None:
        text = elsewhere_save_text(text, running_on)
    line = QHBoxLayout()
    line.setSpacing(6)
    # wraps in a narrow window instead of pushing Start off the row; the "?" or the chevron stays with the last word
    if details is not None:
        words = link_line(text, lambda: details(), SAVE_COPIES_TIP)
        line.addWidget(words, 0)   # only the words are the link
        line.addStretch(1)
    else:
        words = hinted(text, NO_CREW_COPY_TIP if NO_CREW_COPY in text else CREW_TIP)
        line.addWidget(words, 1)

    def update():
        """Put the newest words in place (0.4.9: progress rebuilt every row twice a second)."""
        try:
            now = crew.status(str(world_id).lower())
        except Exception:   # noqa: BLE001 - a copy being written right now: next tick
            return
        if running_on is not None:
            now = elsewhere_save_text(now, running_on)
        shown = getattr(words, "words", None)
        if shown is None and hasattr(words, "text"):
            shown = words.text()
        if now and shown != now and hasattr(words, "setText"):
            words.setText(now)

    line.update_words = update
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


SYNC_GAP = 2 * 60        # seconds between checks for a newer crew save (and whether the crew got ours)
SYNC_FIRST = 30          # the first check, this long after Connect starts
SYNC_NOTE_AFTER_MS = 1000   # a load shorter than this shows nothing at all


def steady(worlds):
    """The listed worlds without the times the site stamps on every answer: rows are rebuilt only when
    something they show changed, not on every sync."""
    return repr([{key: value for key, value in world.items() if not key.endswith("At")} for world in worlds])
SYNC_AFTER_STOP = 20     # a check this long after a crew world stopped on another PC: its last save is ready
# 0.4.9 hotspot test: the first look came before the host's offer reached this PC (its link had just dropped
# and come back), and the next was the 2-minute round: the save sat there 2 m 40 s. Now Connect looks again
# at these seconds after the stop, through the host's whole send window (replication.PUSH_WINDOW).
SYNC_FOLLOW_UP = (20, 35, 50, 70, 95, 125, 165, 215, 280, 360, 450, 560)
START_PATIENCE_S = 120   # how long Worlds keeps showing a start that sharever.app hasn't sent here yet


class PillPlacer(QObject):
    """Keeps a row's words readable in a narrow window: when the status pill would leave the words less than
    WORDS_ROOM, it moves under the world's name; back to the right when there's room again."""

    WORDS_ROOM = 220
    SLACK = 45   # spacing and frames the size hints leave out (measured: real words width = estimate - 45)

    def __init__(self, line, controls):
        super().__init__(line)
        self.line, self.controls = line, controls
        self.pill = next((controls.itemAt(i).widget() for i in range(controls.count())
                          if isinstance(controls.itemAt(i).widget(), Pill)), None)
        row = line.layout()
        self.words = next((row.itemAt(i).layout() for i in range(row.count())
                           if row.itemAt(i).layout() is not None and row.itemAt(i).layout() is not controls), None)
        self.under = False
        if self.pill is not None and self.words is not None:
            line.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.place(watched.width())
        return False

    def place(self, width):
        row = self.line.layout()
        margins = row.contentsMargins()
        others = sum(self.controls.itemAt(i).widget().sizeHint().width() + self.controls.spacing()
                     for i in range(self.controls.count())
                     if self.controls.itemAt(i).widget() not in (None, self.pill))
        badge = row.itemAt(0).widget().sizeHint().width() + row.spacing() if row.itemAt(0).widget() else 0
        room = (width - margins.left() - margins.right() - badge - self.controls.contentsMargins().left() - others
                - self.pill.sizeHint().width() - self.controls.spacing() - self.SLACK)
        under = room < self.WORDS_ROOM
        if under == self.under:
            return
        self.under = under
        if under:
            self.controls.removeWidget(self.pill)
            self.words.insertWidget(1, self.pill, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            self.words.removeWidget(self.pill)
            self.controls.insertWidget(0, self.pill, 0, Qt.AlignmentFlag.AlignVCenter)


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
        # A load that takes more than a second says so in the header, calmly, instead of anything flashing.
        self.sync_note = label("Syncing with sharever.app…", "small")
        self.sync_note.hide()
        actions.addWidget(self.sync_note)
        self.sync_delay = QTimer(self)
        self.sync_delay.setSingleShot(True)
        self.sync_delay.setInterval(SYNC_NOTE_AFTER_MS)
        self.sync_delay.timeout.connect(lambda: self.sync_note.setVisible(self.web.loading))
        self.reload = button("Refresh", lambda: self.refreshing.start(lambda: self.reread_mods() or self.web.load()
                                                                       or self.web.loading), "ghost", "Refresh")
        self.reload.setToolTip("Read the list from sharever.app again")
        from .refresh_feedback import RefreshFeedback
        self.refreshing = RefreshFeedback(self.reload, code="L01")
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

        startup = getattr(getattr(getattr(ctx, "hosting", None), "engine", None), "startup", None)
        folder = getattr(getattr(startup, "path", None), "parent", None)
        self.steps = StartSteps(StepHistory(folder / "start-steps.json" if isinstance(folder, Path) else None))
        layout.addWidget(self.steps.widget)
        # Why the last Start couldn't go ahead (someone else starts it, a start that never finished holds it).
        self.blocked = StartBlocked(on_close=lambda: self.web.unblock())
        layout.addWidget(self.blocked.widget)
        self.steps_timer = QTimer(self)
        self.steps_timer.setInterval(1000)
        self.steps_timer.timeout.connect(self.steps.tick)
        # Get ready to host (0.4.8): the takeover steps ahead of Start, on a checklist card of their own.
        self.ready_host = ReadyToHost(ctx, folder / "ready-to-host.json" if isinstance(folder, Path) else None,
                                      blocked=lambda: host_blocked_reason(ctx), needs_password=self.needs_password,
                                      parent=self)
        self.ready_host.changed.connect(self.ready_changed)
        self.ready_steps = StartSteps(steps=READY_STEPS, total=READY_TOTAL, name="Get ready to host progress")
        layout.addWidget(self.ready_steps.widget)
        # The sharever.app list stays current while Worlds is on screen and Connect's window is in front.
        self.live_timer = QTimer(self)
        self.live_timer.setInterval(1000)
        self.live_timer.timeout.connect(self.live_tick)
        app = QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self.app_state_changed)
        # Crew copies: every SYNC_GAP this PC gets the newest save of its crew's worlds (first one soon after start).
        self.sync_timer = QTimer(self)
        self.sync_timer.setInterval(SYNC_GAP * 1000)
        self.sync_timer.timeout.connect(self.sync_copies)
        self.sync_timer.start()
        QTimer.singleShot(SYNC_FIRST * 1000, self, self.sync_copies)
        self.group = "all"
        self.group_row = QHBoxLayout()
        self.group_row.setSpacing(6)
        self.group_buttons = {}
        for key, text in GROUPS:
            chip = button(text, lambda checked=False, k=key: self.show_group(k), "ghost")
            chip.setAccessibleName(f"Show {text.lower()}" if key != "all" else "Show all worlds")
            self.group_buttons[key] = chip
            self.group_row.addWidget(chip)
        self.group_row.addStretch()
        self.group_bar = QWidget()
        self.group_bar.setLayout(self.group_row)
        self.group_row.setContentsMargins(0, 0, 0, 0)
        self.group_bar.hide()
        layout.addWidget(self.group_bar)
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

        # Until sharever.app's list first arrives: placeholder rows of the real height, never "No worlds yet".
        self.skeleton, skeleton_layout = card(spacing=0, margins=(0, 0, 0, 0))
        skeleton_layout.addWidget(Skeleton(3, "Loading your worlds"))
        self.skeleton.hide()
        layout.addWidget(self.skeleton)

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
            tidied = getattr(ctx.hosting, "tidied", None)
            if tidied is not None:
                tidied.connect(lambda key, freed: ctx.toast(
                    "Old backups cleaned up", f"{size_text(freed) or '0 MB'} freed on this PC.", "info"))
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
        self.web.refresh(load=True, gap=FOCUS_GAP)
        self.refresh()
        self.live_timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.live_timer.stop()

    def sync_copies(self):
        """Load the world list when it's old, then fetch any newer crew save (WebWorlds.sync_copies)."""
        if not self.web.available:
            return
        def then():
            # This PC's own stopped worlds: has a crew PC got their last save yet? Then fetch newer crew saves.
            if not self.web.check_seeds(done=lambda: self.web.sync_copies(done=self.crew_tick)):
                self.web.sync_copies(done=self.crew_tick)

        if time.monotonic() - self.web.loaded_at > SYNC_GAP / 2 and not self.web.loading:
            self.web.load()
            QTimer.singleShot(15000, self, then)
        else:
            then()
        self.crew_timer.start()

    def live_tick(self):
        # Also while another app is in front: a world another PC starts must show here within seconds.
        if self.isVisible():
            self.web.refresh(load=True)

    def app_state_changed(self, state):
        if state == Qt.ApplicationState.ApplicationActive and self.isVisible():
            self.web.refresh(load=True, gap=FOCUS_GAP)

    def web_changed(self):
        refreshing = getattr(self, "refreshing", None)
        if refreshing is not None and refreshing.running and not self.web.loading:
            refreshing.finish(self.web.error or None)
        self.signature = None
        statuses = {world.get("worldId"): world.get("status") for world in self.web.worlds if world.get("crewName")}
        before, self.crew_statuses = getattr(self, "crew_statuses", None), statuses
        if before and any(before.get(world_id) in ("running", "stopping") and status not in ("running", "stopping")
                          for world_id, status in statuses.items()):
            # A crew world just stopped on another PC: its last save is ready there. Get it now, not later.
            for seconds in SYNC_FOLLOW_UP:
                QTimer.singleShot(seconds * 1000, self, self.sync_copies)
        self.refresh()

    def refresh_steps(self):
        """The start card: from the click on Start until friends can join (views.start_steps)."""
        hosting = self.ctx.hosting
        started = self.web.started_here
        recent = started is not None and time.monotonic() - started[1] < START_PATIENCE_S
        phase = getattr(getattr(getattr(hosting, "evidence", None), "phase", None), "name", "")
        if phase in ("READY", "PLAYING") or (phase in ("ATTENTION", "CRASHED") and started is not None
                                              and phase != started[2]):
            # Done, or this start ran into a problem (a problem left over from an earlier run doesn't count).
            self.web.started_here = None
            recent = False
        if phase in ("READY", "PLAYING"):
            self.web.start_failure = None
            if hosting is not None:
                hosting.start_failure = None
        self.blocked.set(self.web.blocked)
        # "Getting ready" only once sharever.app accepted the start (started_here), never at the click.
        state = current_step(self.ctx, requested=recent)
        if self.web.start_failure is not None and failure_resolved(self.web.start_failure, self.web.worlds):
            self.web.start_failure = None
        failure = self.web.start_failure or (getattr(hosting, "start_failure", None) if state is None else None)
        if isinstance(failure, dict) and not self.web.starting:
            if state is None or failure is self.web.start_failure:
                self.show_start_failure(failure)
                self.steps_timer.stop()
                return
        name = started[0] if started is not None else ""
        if not name and hosting is not None and getattr(hosting, "evidence", None) is not None:
            world = hosting.engine.worlds.get(hosting.evidence.world) if hasattr(hosting, "engine") else None
            name = getattr(world, "title", "") if world is not None else ""
        self.steps.set(f"Starting {name}" if name else "Starting your world", state)
        self.steps.set_stop(self.stop_starting if state is not None and can_stop_start(hosting) else None)
        quiet = state is not None and can_stop_start(hosting) and getattr(hosting, "quiet_start", lambda: False)()
        self.steps.set_shown_retry(self.start_shown if quiet else None)
        if state is None:
            self.steps_timer.stop()
        elif not self.steps_timer.isActive():
            self.steps_timer.start()

    def stop_starting(self):
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "stop_starting"):
            return
        if confirm(self.window(), "Stop starting this world?", STOP_STARTING, "Stop starting", destructive=True):
            if getattr(self.ctx, "notifier", None) is not None:
                self.ctx.notifier.expect_stop()
            hosting.stop_starting()
            self.refresh_steps()

    def start_shown(self):
        """The quiet hidden start's offer: stop it, and start ARK with its window shown on this PC from now on."""
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "stop_starting"):
            return
        if confirm(self.window(), "Start again with the server window shown?",
                   "Connect stops this start. Press Start again: ARK then starts with its window shown on this "
                   "PC. You can change this in Settings → Hosting.", "Stop and show the window"):
            self.ctx.ui.set(server_window=True)
            if getattr(self.ctx, "notifier", None) is not None:
                self.ctx.notifier.expect_stop()
            hosting.stop_starting()
            self.ctx.toast("Press Start again", "ARK now starts with its window shown on this PC.")
            self.refresh_steps()

    def needs_password(self, world_id):
        """True when the world needs a server password this PC doesn't have (it didn't come with the save)."""
        engine = getattr(getattr(self.ctx, "hosting", None), "engine", None)
        access = getattr(engine, "access", None)
        try:
            return bool(access is not None and access.get(uuid.UUID(str(world_id)).hex).needs_password)
        except (ValueError, TypeError, AttributeError, OSError):
            return False

    def ready_changed(self):
        self.signature = None
        self.refresh()

    def get_ready(self, world):
        if not self.ready_host.begin(world):
            self.ctx.toast("Try again in a moment", "Connect is already getting another world ready.", "info")

    def refresh_ready(self):
        """The Get ready to host card: the steps while it runs, where it stopped when it didn't finish."""
        ready = self.ready_host
        world_id = ready.working()
        shown = world_id or next((key for key, state in ready.states.items() if state.get("state") == "failed"), None)
        state = ready.state(shown) if shown else None
        if state is None:
            if not self.ready_steps.failed:
                self.ready_steps.set("", None)
            else:
                self.ready_steps.widget.hide()
            return
        name = state.get("name") or "the world"
        if state["state"] == "working":
            self.ready_steps.set(f"Getting {name} ready to host", (state["step"], "", None, None))
            return
        if state["state"] == "failed":
            world = next((item for item in self.web.worlds if str(item.get("worldId") or "").lower() == shown), None)

            def retry():
                ready.dismiss(shown)
                if world is not None:
                    self.get_ready(world)

            self.ready_steps.fail(f"{name} isn’t ready to host yet", state["step"], state.get("reason") or "",
                                  retry if world is not None else None, None, close=lambda: ready.dismiss(shown))
            self.ready_steps.retry.setVisible(world is not None)
            return
        self.ready_steps.set("", None)

    def show_start_failure(self, failure):
        """The start card in its failed state: the step it stopped at, why, Try again and Details."""
        name = failure.get("name") or "your world"

        def retry():
            world = failure.get("world") or next((item for item in self.web.worlds if str(item.get("worldId") or "")
                                                  .lower() == str(failure.get("worldId") or "").lower()), None)
            self.web.start_failure = None
            hosting = self.ctx.hosting
            if hosting is not None:
                hosting.start_failure = None
            if world is not None:
                self.web.start(world)
            self.refresh_steps()

        def details():
            from .start_steps import STEPS
            step = STEPS[max(0, min(len(STEPS) - 1, int(failure.get("step") or 0)))][0]
            when = time.strftime("%H:%M", time.localtime(failure.get("at") or time.time()))
            Dialog(self.window(), f"Starting {name} didn’t finish",
                   f"It stopped at “{step}” at {when}." + "\n\n" + (failure.get("reason") or "") + "\n\nThe save on this PC "
                   "stays as it was: Connect keeps the one it replaces as a backup. Try again starts from the "
                   "beginning; steps already done go quickly.", confirm="Close", cancel=None).exec()

        def close():
            self.web.start_failure = None
            hosting = self.ctx.hosting
            if hosting is not None:
                hosting.start_failure = None
            self.steps.set("", None)
            self.refresh_steps()

        # The card names mods by name; the Workshop number stays in Details. A start never changes the save.
        # Every result card closes (0.4.8: this one stayed with no way to close it).
        self.steps.fail(f"Starting {name} didn’t finish", int(failure.get("step") or 0),
                        named_reason(self.ctx, failure.get("reason") or ""), retry, details, close=close, safe=True)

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
        self.refresh_ready()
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
                     web_requests(ctx), tuple(sorted(self.requested)), web, steady(self.web.worlds),
                     tuple(sorted(self.web.starting)), pulling[0] if pulling else None,
                     host_blocked_reason(ctx) if web else "",
                     self.joinable_signature(web), self.mod_counts(web))
        prep = ctx.preparation
        self.reload.setVisible(web)
        # Refresh stays as it is while a load runs (a second press waits for it): no greying on every sync.
        if self.web.loading:
            if not self.sync_delay.isActive() and not self.sync_note.isVisible():
                self.sync_delay.start()
        else:
            self.sync_delay.stop()
            self.sync_note.hide()
        self.web_note.setText(self.web.error)
        self.web_note.setVisible(web and bool(self.web.error))
        if prep is not None:
            if prep.busy:
                self.files_text.setText("Downloading ARK server files…")
                self.files_action.setText("View progress")
            else:
                self.files_text.setText("To host, download the ARK server files once: about 36 GB, usually 10–15 minutes.")
                self.files_action.setText("Get this PC ready")
            self.files.setVisible(not prep.ready or prep.busy)
        else:
            self.files.hide()
        self.empty_text.setText(
            "Create a world on sharever.app. It shows up here, ready to start."
            if prep is None or prep.ready else
            "Download the ARK server files first (about 36 GB). Then start a world and invite your friends.")
        first_load = (web and (self.web.loading or not self.web.loaded_at) and not self.web.worlds
                      and not self.web.error)
        # Linked, and the site takes the full list, but the heartbeat that turns it on is still on its way:
        # placeholder rows, not the older friends' list for a second (0.4.8).
        session = getattr(getattr(ctx, "device", None), "session", None)
        waiting = callable(getattr(session, "parity_pending", None)) and session.parity_pending() is True
        first_load = first_load or (waiting and not web)
        if self.friends is not None:
            # With the sharever.app list loaded, every crew world is already a row above: one list, not two.
            self.friends.setVisible(not self.web.available and not first_load)
            self.friends.refresh()
            if self.web.available and self.isVisible():
                self.friends.ask()   # the rows' Join buttons need the joinable list too
        shown = bool(worlds or web_rows)
        self.list_card.setVisible(shown)
        self.skeleton.setVisible(bool(first_load))   # also under this PC's own worlds: the web rows come next
        self.empty.setVisible(not shown and not first_load and not self.web.loading)
        self.refresh_deleted(tuple(w.key for w in worlds), reason)
        self.refresh_crew()
        mods = getattr(ctx, "client_mods", None)
        if mods is not None and web:
            # Worlds this PC keeps or hosts: their server mods can be fetched before the first Start.
            hosted = {web_world_id(w) for w in worlds if w.studio and web_world_id(w)}
            hosted |= {w.get("worldId") for w in self.web.worlds if w.get("hostIsThisDevice")}
            mods.track([(w.get("worldId"), w.get("name") or "This world",
                         (w.get("revision"), w.get("modsCount"), w.get("updatedAt"))) for w in self.web.worlds
                        if (w.get("modsCount") or 0) > 0 or w.get("worldId") in getattr(mods, "lists", {})], hosted)
        if signature == self.signature:
            return
        self.signature = signature
        # The rows are rebuilt with painting paused, so a Refresh never shows a half-built or empty list.
        self.setUpdatesEnabled(False)
        try:
            self.rebuild_rows(ctx, worlds, web_rows, web, current, reason)
        finally:
            self.setUpdatesEnabled(True)

    def show_group(self, key):
        """Show only one kind of world (All · Your worlds · Crew worlds · Friends’ worlds)."""
        self.group = key
        self.signature = None
        self.refresh()

    def _groups(self, worlds, web_rows, summaries):
        """The rows' groups, and the filter bar: only when the list has more than one kind of world."""
        kinds = [world_group(summaries.get(web_world_id(world) or "")) for world in worlds]
        kinds += [world_group(world) for world in web_rows]
        present = set(kinds)
        if self.group != "all" and self.group not in present:
            self.group = "all"
        self.group_bar.setVisible(len(present) > 1)
        for key, chip in self.group_buttons.items():
            chip.setProperty("kind", "primary" if key == self.group else "ghost")
            count = len(kinds) if key == "all" else kinds.count(key)
            chip.setText(dict(GROUPS)[key] + (f" · {count}" if count else ""))
            chip.setVisible(key == "all" or key in present)
            repolish(chip)
        return kinds

    def rebuild_rows(self, ctx, worlds, web_rows, web, current, reason):
        self.mod_lines = {}
        self.live_updates = []   # in-place updates of progress words; rows are rebuilt only when they change
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().hide()   # gone at once, not after the next paint
                item.widget().deleteLater()
        word = ctx.view.status()[:2] if ctx.view is not None else ("Stopped", "neutral")
        summaries = self.web.by_id() if web else {}
        kinds = self._groups(worlds, web_rows, summaries)
        wanted = [self.group in ("all", kind) for kind in kinds]
        lines = [self.world_row(world, world.key == current, word, reason,
                                summaries.get(web_world_id(world) or "")) for world, keep in zip(worlds, wanted) if keep]
        lines += [self.web_row(world) for world, keep in zip(web_rows, wanted[len(worlds):]) if keep]
        for index, line in enumerate(lines):
            if index:
                self.list_layout.addWidget(divider())
            self.list_layout.addWidget(line)

    def refresh_mods(self):
        for line in self.mod_lines.values():
            line.refresh()
        if self.signature is not None and self.signature[-1] != self.mod_counts(True):
            self.refresh()   # a world's mod count changed: its row says so now

    def mod_counts(self, web):
        """How many mods each listed world has, as worlds/get last read them (rows show it)."""
        read = getattr(getattr(self.ctx, "client_mods", None), "count", None)
        if not web or not callable(read):
            return ()
        return tuple(read(w.get("worldId")) for w in self.web.worlds)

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

    def reread_mods(self):
        """Refresh reads every world's mods again too (0.4.9: a new mod showed only up to 5 minutes later)."""
        forget = getattr(getattr(self.ctx, "client_mods", None), "forget", None)
        if callable(forget):
            forget()
        return None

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
                item.widget().hide()   # gone at once, not after the next paint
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
        """While Start here runs (the latest save may be on its way from a crew PC), show its progress: the
        words change in place; the rows are rebuilt only when something else changed (0.4.9: a full rebuild
        twice a second made the app flicker and swallow clicks for the whole download)."""
        crew = getattr(self.ctx, "crew", None)
        self.refresh()
        for update in tuple(getattr(self, "live_updates", ())):
            try:
                update()
            except RuntimeError:   # its row was just replaced
                pass
        if crew is None or (crew.starting is None and not self.web.fetching):
            self.crew_timer.stop()

    def get_latest(self, world):
        if self.web.get_latest(world, done=self.crew_tick):
            self.crew_timer.start()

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
            action.setToolTip(pull_tip(summary.get("hostName")))

            def update(action=action, world_id=world_id):
                now = getattr(crew, "pulling", None)
                if now and str(now[0]).lower() == world_id and action.text() != pull_text(now):
                    action.setText(pull_text(now))

            self.__dict__.setdefault("live_updates", []).append(update)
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
        layout.insertWidget(at if at >= 0 else layout.count(), toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        PillPlacer(line, layout)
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
                 ("You are", role_text(world, getattr(getattr(getattr(self.ctx, "social", None), "session", None),
                                                      "host_opt_out", None))), ("Crew", world.get("crewName") or ""),
                 ("Host", world.get("hostName") or ""),
                 ("Mods", str(world.get("modsCount") or 0)),
                 ("Most players", str(world.get("maxPlayers") or "") if world.get("maxPlayers") else "Game default"),
                 ("Password", "Yes" if world.get("passwordProtected") else "No")]
        panel.addLayout(facts_grid(facts))
        if world.get("worldId") and getattr(self.ctx, "client_mods", None) is not None:
            from .mods import ModsPanel
            panel.addWidget(ModsPanel(self.ctx, world.get("worldId"), world.get("name") or "this world"))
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
            actions.addWidget(button("Mods…", lambda checked=False, w=world, m=mods: ModsDialog(self.window(), w, m).exec(),
                                     "ghost"))
        actions.addStretch()
        panel.addLayout(actions)
        if world.studio and web_world_id(world) and getattr(self.ctx, "client_mods", None) is not None:
            from .mods import ModsPanel
            panel.addWidget(ModsPanel(self.ctx, web_world_id(world), world.title))
        if world.studio and not deleted_on_web(self.ctx, world):
            panel.addLayout(web_links(self.ctx, web_world_id(world)))

    @staticmethod
    def row_columns(layout, words):
        """A row's two sides: ``words`` take the room there is, and the status, Details, More and Start sit
        together on the right, centred on the row, always ROW_GAP away from the words."""
        layout.addLayout(words, 1)
        controls = QHBoxLayout()
        controls.setContentsMargins(ROW_GAP - layout.spacing(), 0, 0, 0)
        controls.setSpacing(8)
        layout.addLayout(controls, 0)
        return controls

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
        words.addWidget(label(name, "row-title", wrap=True))
        # Two short lines under the name (0.4.8 feedback): map · mods, then one save line. The rest is in
        # the row's details.
        count = world.get("modsCount") or 0
        read = getattr(getattr(self.ctx, "client_mods", None), "count", None)
        fresh = read(world.get("worldId")) if callable(read) else None
        count = fresh if isinstance(fresh, int) else count   # worlds/get's own list, read within a minute
        place = map_name(world.get("mapId") or "")
        details = [place if place != name else "", f"{count} mod" + ("" if count == 1 else "s") if count else ""]
        info = label(" · ".join(part for part in details if part), "small", wrap=True)
        if world.get("crewName"):
            info.setToolTip(f"Crew: {world['crewName']}")
        info.setVisible(bool(info.text()))
        words.addWidget(info)
        step = step_line(world)
        if step:
            words.addWidget(label(step, "small", wrap=True))
        lock = start_lock(world)
        if lock is not None and lock.get("reason") != "starting" and world.get("status") not in ("running",):
            words.addWidget(label("Stuck on an unfinished start. That PC isn’t running it: you can clear it."
                                  if lock.get("clearable") is True else
                                  "Stuck on an unfinished start. Start it again once it’s cleared.", "warning-small",
                                  wrap=True))
        failure = world.get("statusNote") or last_start_failure_text(world)
        if failure:
            words.addWidget(label(failure, "small", wrap=True))
        ready_text = self.ready_host.row_text(world) if world.get("crewName") else ""
        if ready_text:
            words.addWidget(label(ready_text, "success-small", wrap=True))
        elsewhere = (world.get("hostName") or "") if (world.get("status") == "running"
                                                     and not world.get("hostIsThisDevice")) else None
        copies = crew_line(self.ctx, world.get("worldId"), lambda w=world: self.show_handover(
            w.get("worldId"), w.get("name") or "World", w.get("hostName")),
            running_on=elsewhere) if world.get("crewName") else None
        if copies is not None:
            self.__dict__.setdefault("live_updates", []).append(copies.update_words)
        if copies is not None and ready_text:
            # "Ready to host ✓ · save from …" already says it: one save line. Save copies stays in More.
            while copies.count():
                item = copies.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
        elif copies is not None:
            words.addLayout(copies)
        mods = self.mods_line(world.get("worldId"), name, bool(world.get("hostIsThisDevice")))
        if mods is not None:
            words.addWidget(mods)
        controls = self.row_columns(layout, words)
        status = world.get("status") or ""
        pill = Pill(pill_text(world), STATUS_TONES.get(status, "neutral"))
        pill.setToolTip(world.get("statusNote") or status_text(world))
        controls.addWidget(pill, 0, Qt.AlignmentFlag.AlignVCenter)
        more = button("More", None, "ghost")
        more.setAccessibleName(f"More for {name}")
        menu = QMenu(more)
        menu.addAction("Manage on sharever.app").triggered.connect(
            lambda checked=False, w=world: self.ctx.open_web(web_path(w.get("worldId"))))
        if copies is not None:
            menu.addAction("Save copies…").triggered.connect(lambda checked=False, w=world: self.show_handover(
                w.get("worldId"), w.get("name") or "World", w.get("hostName")))
        if self.web.can_stop(world) and not world.get("hostIsThisDevice"):
            menu.addAction(f"Stop {name}…").triggered.connect(lambda checked=False, w=world: self.web.stop(w))
        if self.web.can_get_latest(world) and not ready_text:
            # Start here does all of it by itself; this does every step but the start ahead of time (0.4.8).
            fetch = menu.addAction("Get ready to host")
            fetch.setToolTip("Gets the newest save from your crew, checks it, puts it in place and checks the "
                             "server files and mods, so Start only has to start the server.")
            fetch.setEnabled(str(world.get("worldId") or "").lower() not in self.web.starting
                             and getattr(getattr(self.ctx, "crew", None), "starting", None) is None
                             and self.ready_host.working() is None)
            fetch.triggered.connect(lambda checked=False, w=world: self.get_ready(w))
        if world.get("crewName"):
            from .save_menu import add_save_actions
            add_save_actions(menu, self, world, name)   # Send save to…, Get newest save, Check save, Reset status
        local = self.web_world(world)
        if local is not None:
            # Also before the first start: the password is kept on this PC and used whenever it hosts the world.
            locked = menu.addAction("Server password and players…")
            locked.setToolTip("Set a server password and the player limit. Both are stored on this PC and used "
                              "whenever this PC hosts the world, also its first start.")
            locked.triggered.connect(lambda checked=False, w=local: self.edit_access(w))
        more.setMenu(menu)
        line.menu = menu
        controls.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        action = self.web_button(world)
        if action is not None:
            action.setMinimumWidth(ACTION_WIDTH)
            controls.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)
            why = action.property("why")
            if why and not action.isEnabled():
                words.addWidget(label(why, "small", wrap=True))   # never a dead button without its reason
        line.setAccessibleName(f"{name}, {status_text(world)}")
        return self.expandable(("web", world.get("worldId")), line, controls,
                               lambda panel, w=world: self.web_details(w, panel))

    def world_row(self, world, is_current, word, reason, summary=None):
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(14)
        layout.addWidget(map_badge(world.map, 44))
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(label(world.title, "row-title", wrap=True))
        details = [map_name(world.map)] if map_name(world.map) != world.title else []
        fresh = world.studio and world.managed_epoch is None and not world.has_verified_save
        deleted = deleted_on_web(self.ctx, world)
        # Two short lines under the name (0.4.8 feedback): map · mods, then one save line. Where it was made,
        # PvE and gamma, Family Sharing: in the row's details.
        if deleted:
            details.append("Deleted on sharever.app")
        elif fresh:
            details.append("Not started yet")
        mods = self.world_mods(world)
        if mods:
            details.append(f"{len(mods)} mod" + ("" if len(mods) == 1 else "s"))
        info = label(" · ".join(part for part in details if part), "small", wrap=True)   # wraps when narrow
        info.setVisible(bool(details))
        if mods:
            info.setToolTip("Mods on this PC, in load order:\n" + "\n".join(
                f"{name} ({number})" if name else f"Workshop item {number}" for number, name in mods))
            info.setAccessibleDescription("Mods: " + ", ".join(name or number for number, name in mods))
        words.addWidget(info)
        copies = crew_line(self.ctx, web_world_id(world), lambda w=world: self.show_handover(
            web_world_id(w), w.title)) if world.studio else None
        if copies is not None:
            words.addLayout(copies)
            self.__dict__.setdefault("live_updates", []).append(copies.update_words)
        mods_line = self.mods_line(web_world_id(world), world.title, True) if world.studio else None
        if mods_line is not None:
            words.addWidget(mods_line)
        controls = self.row_columns(layout, words)
        if is_current:
            controls.addWidget(Pill(*word), 0, Qt.AlignmentFlag.AlignVCenter)
            # A world running here: the button says where it leads (0.4.8: "Open" read as "open the world").
            action = button("Server details", lambda: self.ctx.open_view(HOSTING), "secondary")
            action.setToolTip("See the start’s progress, who’s playing, saves and server details")
        elif deleted:
            controls.addWidget(Pill("Local copy", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
            action = button("Backups", lambda checked=False, w=world: self.show_backups(w), "secondary")
            action.setToolTip("This world was deleted on sharever.app. Its saves stay on this PC until you "
                              "delete it here.")
        elif world.studio and summary is not None:
            status = summary.get("status") or ""
            controls.addWidget(Pill(pill_text(summary), STATUS_TONES.get(status, "neutral")), 0,
                             Qt.AlignmentFlag.AlignVCenter)
            action = self.web_button(summary)
        elif world.studio:
            controls.addWidget(Pill("Not started yet" if fresh else "Stopped", "neutral"), 0,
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
                action = button("Start", lambda checked=False: None, "primary", "Play")
                action.setEnabled(False)
                action.setToolTip("Connect is still connecting to sharever.app. Start works as soon as it’s "
                                  "connected, usually within a few seconds.")
        else:
            controls.addWidget(Pill("Stopped", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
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
        if copies is not None:
            menu.addAction("Save copies…").triggered.connect(
                lambda checked=False, w=world: self.show_handover(web_world_id(w), w.title))
            from .save_menu import add_save_actions
            add_save_actions(menu, self, {"worldId": web_world_id(world), "name": world.title}, world.title)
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
        controls.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        if action is not None:
            action.setAccessibleName(f"{action.text()} {world.title}")
            action.setMinimumWidth(ACTION_WIDTH)
            controls.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)
        return self.expandable(("local", world.key), line, controls,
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

    def delete_forever(self, world):
        ctx = self.ctx
        if ctx.hosting is None or ctx.hosting.busy or ctx.hosting.active() is not False:
            return
        if not confirm(self.window(), f"Delete {world.title} for good?",
                       f"This deletes the backups of {world.title} from this PC. You can’t bring it back here "
                       "afterwards. Copies on other PCs and on sharever.app stay as they are.",
                       "Delete forever", destructive=True):
            return
        self.problem.hide()
        if ctx.hosting.purge_deleted(world):
            ctx.toast(f"Deleting {world.title}", "Connect removes its backups from this PC.", "info")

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
                item.widget().hide()   # gone at once, not after the next paint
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
            if hasattr(hosting, "purge_deleted"):
                gone = button("Delete forever", lambda checked=False, w=world: self.delete_forever(w), "ghost")
                gone.setAccessibleName(f"Delete {world.title} forever")
                gone.setEnabled(not busy)
                gone.setToolTip("Stop the running world first." if busy else
                                "Delete its backups from this PC. This can’t be undone.")
                row_layout.addWidget(gone)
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
                # Accepted: only now the step card shows (0.4.8: before, at the click, so a refusal showed
                # "Starting… · Asking" beside "Couldn’t start" for two minutes).
                phase = getattr(getattr(getattr(self.ctx.hosting, "evidence", None), "phase", None), "name", "")
                self.web.started_here = (title, time.monotonic(), phase)
                self.ctx.toast(f"Starting {title}", "sharever.app is getting its host PC ready. If that’s this "
                               "PC, you’ll see it on Hosting once it’s running.", "info")
            self.refresh()

        if social.request_world(web_world_id(world), "start", done):
            self.requested.add(key)
            self.refresh()

    def web_world(self, summary):
        """A sharever.app world this PC doesn't keep yet, as the World it becomes once it starts here (for its
        password and player limit), or None when this PC can't host it."""
        hosting, prep = self.ctx.hosting, getattr(self.ctx, "preparation", None)
        if hosting is None or not hasattr(hosting, "world_access") or summary.get("role") == "viewer":
            return None
        try:
            key = uuid.UUID(str(summary.get("worldId"))).hex
        except (TypeError, ValueError):
            return None
        root = getattr(getattr(prep, "jobs", None), "root", None)
        return World(key, summary.get("mapId") or "", summary.get("name") or "World",
                     str(root) if root is not None else "", studio=True)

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
        try:
            style = hosting.play_style(world) if hasattr(hosting, "play_style") else None
        except (OSError, ValueError):
            style = None
        try:
            limit = hosting.web_max_players(world) if world.studio and hasattr(hosting, "web_max_players") else None
        except (OSError, ValueError):
            limit = None   # a world that never ran here has no settings file yet
        dialog = AccessDialog(self.window(), world, access, running, style, limit, owner=self.owns(world))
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

    def owns(self, world):
        """True when this player may set the world's server password: any world made on this PC, and a web
        world whose owner they are on sharever.app. Not while sharever.app's list isn't loaded yet."""
        if not world.studio:
            return True
        listed = self.web.by_id().get(str(web_world_id(world) or "").lower())
        if listed is None:
            return False
        return listed.get("role") == "owner"

    def show_handover(self, world_id, name, host_name=None):
        """The Save copies panel of a crew world."""
        from .handover_panel import HandoverDialog
        if world_id and host_name is None:   # a world kept on this PC: who hosts it, as sharever.app says
            host_name = next((w.get("hostName") for w in getattr(self.web, "worlds", None) or ()
                              if str(w.get("worldId") or "").lower() == str(world_id).lower()), None)
        if world_id:
            HandoverDialog(self.window(), self.ctx, world_id, name, self.web, host_name).exec()

    def show_backups(self, world):
        BackupsDialog(self.window(), self.ctx, world).exec()
