"""Diagnostics: plain-language health checks, recent activity and a shareable report."""

import json
from collections import deque
from datetime import datetime
from pathlib import Path

import threading

import shiboken6
from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QFrame, QHBoxLayout, QSizePolicy, QSystemTrayIcon, QVBoxLayout, QWidget

from .. import event_log
from ..background import read_later
from ..components import (TONES, Dot, FoldCard, IconTile, OneLine, button, card, divider, hinted, icon, label, repolish,
                          set_shown)
from ..device_protocol import AGENT_VERSION
from ..device_session import ConnectionState
from ..frame_clock import when_idle
from ..pages import header, page
from ..server_preparation import MIN_FREE, windows_supported
from ..windows_version import windows_version
from .parts import GAP, Dial
from .settings_tiles import TileGrid
from .state import size_text

EVENTS = {
    "app_started": "Connect started",
    "app_activated": "Window opened",
    "window_hidden_to_tray": "Window closed, Connect kept running",
    "app_exit": "Connect closed",
    "preferences_read_failed": "Settings couldn’t be read, defaults used",
    "preferences_write_failed": "A setting couldn’t be saved",
    "web_open_failed": "Browser couldn’t be opened",
    "host_status_unavailable": "Hosting state couldn’t be checked",
    "device_waiting": "Waiting for this PC to be approved",
    "device_connected": "This PC connected to Sharever",
    "device_connection_lost": "Connection to Sharever lost",
    "device_reconnect_required": "This PC needs to sign in again",
    "ark_join": "Opening ARK",
    "ark_launch": "ARK server started",
    "crew_worlds_failed": "Friends’ worlds couldn’t be read",
    "network_backend": "Sharever Network",
    "connect_reset": "Reset Connect",
}
NETWORK_WORDS = {"ok": "connected to Sharever", "network": "couldn’t reach Sharever",
                 "rate_limited": "Sharever asked to wait a moment", "not_running": "the world isn’t running",
                 "world_not_running": "the world isn’t running", "not_announced": "announcing this PC again",
                 "key_in_use": "another PC uses this PC’s network identity",
                 "unauthorized": "this PC needs to sign in again", "forbidden": "not allowed for this world",
                 "server_error": "Sharever had a problem", "invalid_request": "Sharever refused a request",
                 "backend": "Sharever had a problem"}
RESET_WORDS = {"X10": "done", "X00": "done for one world", "X11": "refused: a world runs here",
               "X01": "refused: the world runs here"}
WARNINGS = {"preferences_read_failed", "preferences_write_failed", "web_open_failed", "host_status_unavailable",
            "device_connection_lost", "device_reconnect_required"}
MARKS = {"success": "✓", "warning": "!", "error": "×", "neutral": "i"}   # neutral: information, not a check
# On screen the marks are the app's own icons (redesign phase 6), drawn the same on every PC and font; the text
# marks above stay for the copied report.
MARK_ICONS = {"success": "Check", "warning": "Alert", "error": "Close", "neutral": "Info"}


TAIL_BYTES = 64 * 1024   # the newest lines are at the end: only this much of the log is read (it grows to MBs)


def tail_lines(path, limit):
    """The last ``limit`` lines of ``path``, reading only its end (redesign phase 2: Diagnostics read the
    whole events log, close to 1 MB, on the UI thread on every refresh)."""
    with open(path, "rb") as source:
        source.seek(0, 2)
        size = source.tell()
        reach = TAIL_BYTES
        while True:
            start = max(0, size - reach)
            source.seek(start)
            chunk = source.read(size - start)
            lines = chunk.split(b"\n")
            if start > 0:
                lines = lines[1:]   # the first one is cut off
            lines = [line for line in lines if line.strip()]
            if len(lines) >= limit or start == 0:
                return [line.decode("utf-8", "replace") for line in lines[-limit:]]
            reach *= 4


def recent_events(path, limit=8):
    try:
        lines = deque(tail_lines(path, limit), maxlen=limit)
    except OSError:
        return []
    events = []
    for line in reversed(lines):
        try:
            data = json.loads(line)
            when = datetime.fromisoformat(data["at"]).astimezone()
            text, warn = event_words(data)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if events and events[-1][1].split(" ×")[0] == text:
            # The same line again: one line with ×N (the newest time stays shown)
            count = int(events[-1][1].split(" ×")[1]) + 1 if " ×" in events[-1][1] else 2
            events[-1] = (events[-1][0], f"{text} ×{count}", events[-1][2])
            continue
        events.append((when.strftime("%H:%M"), text, warn))
    return events


def event_words(data):
    """(plain words, warning?) for one connect.jsonl line: never an internal event name."""
    event, code = data["event"], data.get("code")
    if event == "network_backend":
        words = NETWORK_WORDS.get(code, "something changed")
        bad = code not in ("ok", None)
        return f"Sharever Network: {words}" + (f" (code {code})" if bad else ""), bad
    if event == "connect_reset":
        return f"Reset Connect: {RESET_WORDS.get(code, 'done')} (code {code})", code in ("X11", "X01")
    if event == "crew_worlds_failed":
        return f"Friends’ worlds couldn’t be read (code {code})", True
    return EVENTS.get(event, "Connect noted something (details in the logs folder)"), event in WARNINGS


def summary_text(results):
    """The header: information rows (neutral) aren't checks; a check that needs attention is named."""
    bad = [title for title, _, tone in results if tone in ("warning", "error")]
    if not bad:
        return "All checks look good."
    return f"{len(bad)} need{'s' if len(bad) == 1 else ''} attention: {', '.join(bad)}."


UNNAMED = "Unnamed world"
WORLD_SETTINGS = "World settings"
CHECKS = 13   # at most this many checks show


def world_name(crew, world_id):
    """The world's name from what this PC knows (its own worlds, steps, its copies), or a plain stand-in. A step keeps
    the name the world had then, so this PC's record of the world comes first: it follows a rename."""
    try:
        import uuid
        key = uuid.UUID(str(world_id)).hex
        world = (getattr(getattr(crew, "engine", None), "worlds", None) or {}).get(key)
        name = getattr(world, "title", None)
    except (ValueError, AttributeError, TypeError):
        name = None
    log = getattr(crew, "log", None)
    if not name:
        name = log.title(world_id) if log is not None else None
    if not name:
        try:
            name = (crew.store.newest(world_id) or {}).get("title")
        except Exception:   # noqa: BLE001
            name = None
    return name or UNNAMED


SEED_WORDS = {"held": "newest save is on this PC; sent when a crew PC asks",
              "sent": "offered, waiting for a crew PC to take it",
              "sending": "being offered to the crew", "failed": "couldn’t be offered (see Save copies)"}


def storage_line(ctx):
    """("Saves and backups", "210 MB in total …", tone) for Connect's save copies on this PC, or None."""
    from ..save_storage import usage
    hosting = getattr(ctx, "hosting", None)
    engine = getattr(hosting, "engine", None)
    worlds = getattr(engine, "worlds", None)
    if not isinstance(worlds, dict):
        return None
    crew = getattr(ctx, "crew", None)
    folder = getattr(crew, "folder", None)
    prep = getattr(ctx, "preparation", None)
    try:
        used = usage([(world.install, world.key) for world in worlds.values()],
                     Path(folder).parent if folder else None, getattr(prep, "root", None))
    except Exception:   # noqa: BLE001 - a size is never worth a broken page
        return None
    parts = [f"backups {size_text(used['snapshots'] + used['backups']) or '0 MB'}",
             f"crew copies {size_text(used['crew']) or '0 MB'}"]
    return ("Saves and backups", f"{size_text(used['total']) or '0 MB'} in total ({', '.join(parts)}). Old ones are "
                                 "removed by themselves.",
            "warning" if used["total"] > 20 * 1024**3 else "success")


def network_check(ctx):
    """("Sharever Network", detail, tone) from the running engine itself, or None without crew hosting."""
    crew = getattr(ctx, "crew", None)
    transport = getattr(getattr(crew, "sender", None), "transport", None)
    link = getattr(transport, "link", None)
    if link is None:
        return None
    supervisor = getattr(link, "supervisor", None)
    if supervisor is None:
        return "Sharever Network", "Not running now · starts when a world or a save copy needs it", "neutral"
    try:
        # The last answer, never a wait for netd: this runs on the UI thread at every refresh, and a fold
        # moving meanwhile stalled for as long as netd took to answer (build14: Diagnostics jumped).
        read = getattr(supervisor, "status_cached", None) or supervisor.status
        status = read() or {}
    except Exception:   # noqa: BLE001
        status = {}
    state = getattr(supervisor, "state", None) or (status.get("supervisor") or {}).get("state")
    recoveries = list(getattr(supervisor, "recoveries", ()) or ())
    note = f" · {recoveries[-1]}" if recoveries else ""
    if state in ("running", "starting") and status.get("version"):
        from sharever_network.supervisor import REQUIRED_API
        level = status.get("api") or 0
        if level < REQUIRED_API:
            return ("Sharever Network", f"An older version is running ({status['version']}). Reset Connect replaces "
                                        "it. (code N03)", "warning")
        return "Sharever Network", f"Running · {status['version']}{note}", "success"
    if state in ("starting", "restarting"):
        return "Sharever Network", f"Starting…{note}", "neutral"
    if state == "error":
        error = str(getattr(supervisor, "error", "") or "it didn’t start")[:160].rstrip(". ")
        code = "" if "(code N" in error else " (code N01)"
        return "Sharever Network", f"Not running: {error}. Connect tries again by itself.{code}", "warning"
    return "Sharever Network", f"Not running now · starts when a world or a save copy needs it{note}", "neutral"


def install_root(crew):
    """The managed ARK install crew hosting uses, or None."""
    install = getattr(crew, "install", None)
    try:
        return install() if callable(install) else None
    except Exception:   # noqa: BLE001 - a check line never breaks Diagnostics
        return None


def travel_state(root):
    """((words, tone) or None, travel.LocalLines or None) for the install at ``root``: whether the world's settings
    matched the last host's after the newest handover, and the settings that are only in the save. Reads INI files:
    DiagnosticsView calls it off the UI thread."""
    from ..travel import ini_check_words, last_ini_check, local_lines
    checked = ini_check_words(last_ini_check(root))
    try:
        report = local_lines(root)
    except Exception:   # noqa: BLE001 - an unreadable INI is no reason to lose the other checks
        report = None
    return checked, report


def world_settings_tip(crew, report):
    """("World settings", detail, "neutral"): settings of a world that are only in its save (travel.LocalLines), or
    None. A tip with its own buttons, never a fault: they move with the save."""
    if report is None or report.silenced:
        return None
    from ..travel import local_lines_words
    name = world_name(crew, report.world_id)
    return WORLD_SETTINGS, local_lines_words(report, "a world" if name == UNNAMED else name), "neutral"


def settings_travel(crew):
    """(words, tone) for whether the world's settings matched the last host's after the newest handover, or
    None (travel.ini_check; handover safety, 20 Dec)."""
    root = install_root(crew)
    if root is None:
        return None
    return travel_state(root)[0]


_READ = object()


def handover_check(ctx, settings=_READ):
    """("Save copies", detail, tone): whether crew saves reach sharever.app and the crew, or None when crew
    hosting is off. ``settings``: settings_travel's answer when the caller already has it (the page reads it
    off the UI thread); read here otherwise."""
    crew = getattr(ctx, "crew", None)
    if crew is None or not getattr(crew, "available", False):
        return None
    from ..handover_log import STEP_WORDS
    log, reports = getattr(crew, "log", None), getattr(crew, "reports", None)
    problem = getattr(reports, "problem", "") if reports is not None else ""
    if isinstance(problem, str) and problem:   # words only: anything else is not a problem to show
        return "Save copies", problem, "warning"
    worlds = list(getattr(log, "worlds", {}) or {}) if log is not None else []
    for world_id in reversed(worlds):
        last = log.last(world_id)
        earlier = getattr(log, "earlier", None)
        if last is not None and last["step"] == "failed" and not (callable(earlier) and earlier(world_id)):
            name = world_name(crew, world_id)
            name = name if name != UNNAMED else "A crew world"
            return "Save copies", f"{name}: {last['detail']}", "warning"
    if log is not None and log.live:
        return "Save copies", "A save is on its way right now", "neutral"
    seeds = dict(getattr(getattr(crew, "sender", None), "seeds", None) or {})
    if seeds and not worlds:
        # Read live from what this PC offers now (a reset clears the steps, never the offer itself).
        lines = sorted(f"{world_name(crew, world_id)} – {SEED_WORDS.get(getattr(seed, 'state', ''), 'offered')}"
                       for world_id, seed in seeds.items())
        failed = any(getattr(seed, "state", "") == "failed" for seed in seeds.values())
        return "Save copies", "\n".join(lines), "warning" if failed else "neutral"
    waiting = len(reports.pending()) if reports is not None else 0
    if waiting:
        return "Save copies", f"{waiting} save report{'s' if waiting > 1 else ''} waiting to reach Sharever",             "neutral"
    if settings is _READ:
        settings = settings_travel(crew)
    if settings is not None and settings[1] == "warning":
        return "Save copies", settings[0], "warning"
    if worlds:
        last = log.last(worlds[-1])
        when = datetime.fromtimestamp(last["at"]).strftime("%H:%M") if last else ""
        words = STEP_WORDS.get(last["step"], last["step"]) if last else ""
        detail = f"Working · {words}" + (f" at {when}" if when else "")
        return "Save copies", detail + (f"\n{settings[0]}" if settings else ""), "success"
    return "Save copies", "No save copied yet", "neutral"


# What each check is about, as a picture (its state is the mark, or the colour under "needs a look").
PICTURES = {"Windows": "window", "Saves and backups": "save", "Sharever connection": "globe",
            "ARK: Survival Evolved": "controller", "Server files": "folder", "Free space": "drive", "Hosting": "pc",
            "Notification area": "bell", "Sleep and power": "power", "Private world": "Lock", "Self-check": "refresh",
            "Sharever Network": "link", "Save copies": "users", WORLD_SETTINGS: "Puzzle"}
STATE_WORDS = {"success": "OK", "warning": "Needs attention", "error": "Problem", "neutral": "Information"}
SHORT = 46   # characters a tile's line may have; the rest is behind its "?"


def in_short(detail, tone):
    """(the line on a tile, what its "?" says): the first fact, or only that it is fine when that takes a sentence."""
    first, _, rest = detail.partition(" · ")
    if tone in ("warning", "error") or len(detail) <= SHORT:
        return "" if detail == "OK" else detail, ""
    if len(first) <= SHORT:
        return first, detail
    return "", detail   # its mark says how it stands


class CheckRow(QWidget):
    """One check that needs a look: its picture in the colour of its state, its name and all of its words at the top.
    ``attach`` puts a widget under them (the local-lines actions)."""

    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 12)
        layout.setSpacing(14)
        self.mark = IconTile("Alert", 36, "warning")
        layout.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignTop)
        self.words = words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label("", "row-title", wrap=True)
        self.detail = label("", "small", wrap=True)
        words.addWidget(self.title)
        words.addWidget(self.detail)
        words.addStretch(1)   # any height to spare goes below the words, never between them
        layout.addLayout(words, 1)
        self.attached = None

    def attach(self, widget):
        """``widget`` under the detail (moved here from wherever it was), or nothing with None."""
        if self.attached is widget:
            return
        if self.attached is not None and self.attached.parentWidget() is self:
            self.words.removeWidget(self.attached)
            self.attached.hide()
        self.attached = widget
        if widget is not None:
            self.words.insertWidget(2, widget)
            widget.show()

    def set(self, title, detail, tone):
        self.title.setText(title)
        self.detail.setText(detail)
        colour = TONES[tone]
        self.mark.setPixmap(icon(PICTURES.get(title, "Info"), colour, 16).pixmap(16, 16))
        if self.mark.property("tone") != tone:
            self.mark.setProperty("tone", tone)
            repolish(self.mark)
        self.mark.setAccessibleName(STATE_WORDS[tone])
        self.setAccessibleName(f"{title}: {detail}")


class CheckTile(QFrame):
    """One check at a glance: its picture, its name, one short line and a mark for its state."""

    def __init__(self):
        super().__init__()
        self.setObjectName("checkTile")
        self.setMinimumWidth(1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(12)
        self.tile = IconTile("Info", 36)
        layout.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.title = hinted("", "", "row-title")
        self.mark = label("")
        self.mark.setFixedSize(16, 16)
        top.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.title, 1)
        self.detail = label("", "small", wrap=True)
        words.addLayout(top)
        words.addWidget(self.detail)
        words.addStretch(1)
        layout.addLayout(words, 1)

    def set(self, title, detail, tone):
        short, whole = in_short(detail, tone)
        if title != self.title.text():
            self.title.setText(title)
            self.tile.set_icon(PICTURES.get(title, "Info"))
        self.title.set_tip(whole)
        if short != self.detail.text():
            self.detail.setText(short)
        set_shown(self.detail, bool(short))
        colour = {"success": "secondary", "neutral": "muted"}.get(tone, TONES[tone])
        self.mark.setPixmap(icon(MARK_ICONS[tone], colour, 16).pixmap(16, 16))
        self.mark.setAccessibleName(STATE_WORDS[tone])
        self.setAccessibleName(f"{title}: {detail}")


class EventRow(QWidget):
    """One line of the activity log: the time, a dot (amber when something went wrong) and what happened."""

    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.setSpacing(12)
        self.time = label("", "small")
        self.time.setFixedWidth(40)
        self.dot = Dot("neutral")
        self.words = OneLine("", "body")
        layout.addWidget(self.time)
        layout.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.words, 1)

    def set(self, when, words, warn):
        self.time.setText(when)
        self.dot.set_tone("warning" if warn else "neutral")
        self.words.setText(words)


PRIVATE_OK = "Only friends through Sharever Network can reach it"
PRIVATE_UNKNOWN = "Checked each time a world starts"
PRIVATE_BAD = "Connect couldn’t confirm it’s closed to the internet. Stop the world and start it again."


def awake_check(ctx, battery=None):
    """Sleep and power: whether Connect keeps this PC awake now, Modern Standby, and the battery."""
    from ..keep_awake import on_battery

    on, standby = getattr(ctx.hosting, "awake", (False, False)) if ctx.hosting is not None else (False, False)
    if on:
        detail = "Keeping this PC awake: yes (hosting, downloading or sending a save)"
        if standby:
            detail += " · the screen stays on, as this PC uses Modern Standby"
    else:
        detail = "Keeping this PC awake: only while hosting, downloading or sending a save"
        if standby:
            detail += " · this PC uses Modern Standby: its screen stays on then"
    battery = on_battery() if battery is None else battery
    if battery is True:
        return "Sleep and power", detail + " · On battery: plug in the charger while hosting", "warning"
    return "Sleep and power", detail, "success"


def privacy_check(ctx):
    """("Private world", ...): the running server's ports answer only Sharever Network (ark_firewall). "Stop
    the world and start it again" only while a world runs: the hosting view (``ctx.view``) saying none does
    wins over a run record still being written (22 Dec)."""
    engine = getattr(getattr(ctx, "hosting", None), "engine", None)
    if engine is None or not hasattr(engine, "protection_ok"):
        return None
    view = getattr(ctx, "view", None)
    if getattr(engine, "run", None) is None or (view is not None and getattr(view, "running", None) is False):
        return ("Private world", PRIVATE_UNKNOWN, "neutral")
    return ("Private world", PRIVATE_OK, "success") if engine.protection_ok is True else (
        "Private world", PRIVATE_BAD, "warning")


class _Counted(QObject):
    done = Signal(object)   # the saves' size, counted on a thread, handed to the UI thread


TRAVEL_FRESH_S = 30   # the settings-travel state (INI files) is read again at most this often, or on demand


class DiagnosticsView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._counter = _Counted(self)
        self._counted = self._counter.done
        self._counted.connect(self.storage_counted)
        self._travel_hand = _Counted(self)
        self._travel_hand.done.connect(self.travel_read)
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        header(layout, "Diagnostics")
        layout.setSpacing(GAP)
        again = button("Check again", lambda: self.checking.start(self.checks_now), "secondary", "Refresh")
        from .refresh_feedback import RefreshFeedback
        self.checking = RefreshFeedback(again, idle="Check again", busy="Checking…", done="Checked just now",
                                        code="L02")

        # The state first and big, then only what needs a look, then what to do with the report.
        status, status_layout = card(spacing=0, margins=(22, 20, 22, 18))
        band = QHBoxLayout()
        band.setSpacing(16)
        self.dial = Dial("Check")
        band.addWidget(self.dial, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.headline = label("", "panel-title", wrap=True)
        self.headline.setObjectName("diagnosticsHeadline")
        words.addWidget(self.headline)
        self.summary = label("", "small", wrap=True)
        words.addWidget(self.summary)
        band.addLayout(words, 1)
        band.addWidget(again, 0, Qt.AlignmentFlag.AlignVCenter)
        status_layout.addLayout(band)
        self.problem_box = QWidget()
        self.problem_box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)   # no page's spare room
        problems = QVBoxLayout(self.problem_box)
        problems.setContentsMargins(5, 12, 0, 0)
        problems.setSpacing(0)
        self.problem_rows = [CheckRow() for _ in range(CHECKS)]
        for item in self.problem_rows:
            problems.addWidget(item)
        status_layout.addWidget(self.problem_box)
        status_layout.addSpacing(16)
        status_layout.addWidget(divider())
        status_layout.addSpacing(14)
        self.copy = button("Copy report", self.copy_report, "secondary", "Copy")
        self.copy.setToolTip("Copies a short report without passwords, keys or file paths")
        self.save = button("Save diagnostics", self.save_diagnostics, "secondary", "Download")
        self.save.setToolTip("Saves a zip of Connect’s logs. Personal data, passwords and keys are removed first.")
        self.get_help = button("Get help", self.open_help, "ghost", "Help")
        self.get_help.setToolTip("Look up what these checks found in Help")
        tools = QHBoxLayout()
        tools.setSpacing(10)
        for control in (self.copy, self.save, self.get_help):
            tools.addWidget(control)
        tools.addStretch()
        status_layout.addLayout(tools)
        from .local_lines import LocalLinesPanel
        self.local_panel = LocalLinesPanel(ctx, self.problem_box)   # under the World settings row when it applies
        self.local_panel.hide()
        self.local_panel.changed.connect(self.travel_changed)
        self.status_card = status   # the checks at a glance: Help's "Find out what's wrong" lights this
        layout.addWidget(status)

        self.rows = [CheckTile() for _ in range(CHECKS)]
        self.all_checks = FoldCard("shield", "All checks", expanded=True, body_margins=(20, 0, 20, 16))
        self.all_checks.rows_layout.addSpacing(8)
        self.all_checks.rows_layout.addWidget(TileGrid(self.rows, most=3, least=250, gap=6))
        layout.addWidget(self.all_checks)

        self.activity = FoldCard("history", "Activity log", body_margins=(20, 0, 20, 16))
        inside = self.activity.rows_layout
        inside.addSpacing(6)
        self.event_rows = [EventRow() for _ in range(8)]
        for item in self.event_rows:
            inside.addWidget(item)
        self.no_events = label("Nothing yet", "small")
        inside.addWidget(self.no_events)
        inside.addSpacing(10)
        self.logs = button("Open logs folder", self.open_logs, "secondary", "Folder")
        self.reset = button("Reset Connect…", self.reset_state, "ghost", "Refresh")
        self.reset.setToolTip("Stops stuck copies and starts Sharever Network again. Your worlds, saves and "
                              "settings stay.")
        foot = QHBoxLayout()
        foot.setSpacing(10)
        foot.addWidget(self.logs)
        foot.addWidget(self.reset)
        foot.addStretch()
        inside.addLayout(foot)
        layout.addWidget(self.activity)
        layout.addStretch()
        self.results = []

        for source in (ctx.hosting, ctx.preparation):
            if source is not None:
                source.changed.connect(self.refresh_soon)
        if ctx.device is not None:
            ctx.device.changed.connect(self.refresh_soon)
        self.refresh()

    def refresh_soon(self, *_):
        """A change elsewhere: read the checks again, but not while something moves (a fold opening here, or a
        page sliding in) and not while the page isn't showing; it reads again when it shows."""
        if not self.isVisible():
            self._stale = True
            return
        when_idle(("diagnostics", id(self)), lambda: shiboken6.isValid(self) and self.refresh())

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "_stale", False):
            self._stale = False
            self.refresh_soon()

    def log_path(self):
        sink = getattr(self.ctx.diagnostics, "sink", None)
        name = getattr(sink, "baseFilename", None)
        return Path(name) if name else None

    def open_logs(self):
        path = self.log_path()
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def checks_now(self):
        self.rerun()
        self.checking.finish(None)
        return True

    def rerun(self):
        if self.ctx.preparation is not None:
            self.ctx.preparation.scan()
        self._travel = None   # read the INIs again
        self.local_panel.access = None   # and ask sharever.app again whether the world can keep them
        self.refresh()

    def checks(self):
        ctx = self.ctx
        results = []
        if windows_supported():
            results.append(("Windows", "Supported for hosting", "success"))
        else:
            results.append(("Windows", "Hosting needs Windows 10 or 11, 64-bit", "warning"))
        if ctx.device is not None:
            state = ctx.device.connection.state
            headline, detail, tone = ctx.device.summary()
            if state is ConnectionState.NOT_CONNECTED:
                tone = "warning"
            results.append(("Sharever connection", f"{headline} · {detail}", tone))
        else:
            results.append(("Sharever connection", "Not available in this build", "neutral"))
        prep = ctx.preparation
        if prep is not None:
            found = prep.client_found()
            away = prep.client_away()
            results.append(("ARK: Survival Evolved",
                            "Checking…" if found is None else ("Found in Steam" if found else
                                                               f"On {away}, which isn’t connected. Plug it in." if away else
                                                               "Not found. Install it in Steam or locate it in Settings."),
                            "neutral" if found is None else ("success" if found else "warning")))
            if prep.busy:
                results.append(("Server files", f"{prep.doing()} now", "warning"))
            else:
                results.append(("Server files", f"Found on {prep.jobs.root.anchor.rstrip(chr(92) + '/')} (verified)" if prep.ready else
                                "Their drive isn’t connected" if prep.drive_state == "away" else
                                "Waiting for the drive to answer" if prep.drive_state == "waiting" else
                                "Not found on this PC yet", "success" if prep.ready else "neutral"))
            free = prep.free_bytes_shown()
            if free is None:
                results.append(("Free space", "Couldn’t check the storage drive", "warning"))
            else:
                enough = free >= prep.needed_bytes() or prep.ready
                results.append(("Free space", f"{size_text(free)} free on the storage drive",
                                "success" if enough else "warning"))
        if ctx.view is not None:
            word, tone, _ = ctx.view.status()
            detail = "No world running" if word == "Stopped" else (
                f"{ctx.view.world_title()} · {word}" if ctx.view.running else word)
            results.append(("Hosting", detail,
                            "error" if tone == "error" else ("success" if word in ("Hosting", "Stopped") else tone)))
        else:
            results.append(("Notification area", "Available" if QSystemTrayIcon.isSystemTrayAvailable()
                            else "Unavailable. Closing the window quits Connect.", "success"
                            if QSystemTrayIcon.isSystemTrayAvailable() else "warning"))
        results.append(awake_check(ctx))
        privacy = privacy_check(ctx)
        if privacy is not None:
            results.append(privacy)
        watchdog = getattr(ctx, "watchdog", None)
        if watchdog is not None:
            results.append(watchdog.line())
        network = network_check(ctx)
        if network is not None:
            results.append(network)
        settings, report = self.travel_check()
        handover = handover_check(ctx, settings=settings)
        tip = world_settings_tip(getattr(ctx, "crew", None), report)
        results += [result for result in (handover, tip) if result is not None]
        storage = self.storage_check()
        if storage is not None:
            results.insert(1, storage)
        return results[:CHECKS]

    def storage_check(self, now=None):
        """"Saves and backups: 210 MB in total" (0.4.9), read again at most once a minute."""
        import time
        now = time.monotonic() if now is None else now
        cached = getattr(self, "_storage", None)
        if cached is not None and now - cached[0] < 60:
            return cached[1]
        # Counting the saves walks every backup folder: on a thread, never on the UI thread (it took long
        # enough with many backups to stall a fold). The last count shows meanwhile, and the row comes back
        # when the new count is in.
        self._storage = (now, cached[1] if cached is not None else None)
        if not getattr(self, "_counting", False):
            self._counting = True
            ctx, done = self.ctx, self._counted

            def count():
                try:
                    result = storage_line(ctx)
                except Exception:   # noqa: BLE001 - a size is never worth a broken page
                    result = None
                try:
                    done.emit(result)
                except RuntimeError:   # the page was closed meanwhile
                    pass
            threading.Thread(target=count, name="diagnostics-storage", daemon=True).start()
        return self._storage[1]

    def storage_counted(self, result):
        self._counting = False
        if not shiboken6.isValid(self):
            return
        stamp = getattr(self, "_storage", (0.0, None))[0]
        self._storage = (stamp, result)
        self.refresh_soon()

    def travel_check(self, now=None):
        """(settings words or None, travel.LocalLines or None): read on a thread (it opens the applied INIs and
        hashes their lines), at most every TRAVEL_FRESH_S or when asked again; the last answer meanwhile."""
        import time
        now = time.monotonic() if now is None else now
        cached = getattr(self, "_travel", None)
        if cached is not None and now - cached[0] < TRAVEL_FRESH_S:
            return cached[1]
        last = cached[1] if cached is not None else getattr(self, "_travel_last", (None, None))
        self._travel = (now, last)
        root = install_root(getattr(self.ctx, "crew", None))
        if root is None:
            self._travel = (now, (None, None))
            return self._travel[1]
        if not getattr(self, "_travel_reading", False):
            self._travel_reading = True
            done = self._travel_hand.done

            def read():
                try:
                    result = travel_state(root)
                except Exception:   # noqa: BLE001 - a check line never breaks Diagnostics
                    result = (None, None)
                try:
                    done.emit(result)
                except RuntimeError:   # the page was closed meanwhile
                    pass
            threading.Thread(target=read, name="diagnostics-travel", daemon=True).start()
        return last

    def travel_read(self, result):
        self._travel_reading = False
        if not shiboken6.isValid(self):
            return
        stamp = getattr(self, "_travel", None)
        self._travel = (stamp[0] if stamp is not None else 0.0, result)
        self._travel_last = result
        self.refresh_soon()

    def travel_changed(self):
        """Keep with the world or Leave them as they are was chosen: read the lines again."""
        self._travel = None
        self.refresh_soon()

    def place_local_panel(self, told):
        """The local-lines actions under the row that names them, or nowhere."""
        report = getattr(self, "_travel_last", (None, None))[1]
        target = next((row_widget for row_widget, result in zip(self.problem_rows, told)
                       if result[0] == WORLD_SETTINGS), None) if report is not None else None
        for row_widget in self.problem_rows:
            if row_widget is not target and row_widget.attached is self.local_panel:
                row_widget.attach(None)
        if target is None:
            self.local_panel.hide()
            return
        crew = getattr(self.ctx, "crew", None)
        self.local_panel.show_report(report, install_root(crew), world_name(crew, report.world_id))
        target.attach(self.local_panel)

    def refresh(self, *_):
        self.results = self.checks()
        for row_widget, result in zip(self.rows, self.results):
            row_widget.set(*result)
            row_widget.show()
        for row_widget in self.rows[len(self.results):]:
            row_widget.hide()
        bad = [result for result in self.results if result[2] in ("warning", "error")]
        self.headline.setText("Everything looks good" if not bad else (
            "One thing needs a look" if len(bad) == 1 else f"{len(bad)} things need a look"))
        _words, share, fine = self.glance()
        self.dial.set_share(share)
        self.dial.set_icon("Check" if fine else "Alert")
        told = bad + [result for result in self.results if result[0] == WORLD_SETTINGS]   # the tip comes last
        for row_widget, result in zip(self.problem_rows, told):
            row_widget.set(*result)
            row_widget.show()
        for row_widget in self.problem_rows[len(told):]:
            row_widget.hide()
        self.place_local_panel(told)
        self.problem_box.setVisible(bool(told))
        # The rows below already name what needs a look; with nothing wrong, say what was checked.
        checked = sum(1 for result in self.results if result[2] != "neutral")
        self.summary.setText(f"Connect checked {checked} things on this PC." if not bad else "")
        self.summary.setVisible(not bad)
        path = self.log_path()
        events = recent_events(path) if path else []
        for item, event in zip(self.event_rows, events):
            item.set(*event)
        for index, item in enumerate(self.event_rows):
            set_shown(item, index < len(events))
        set_shown(self.no_events, not events)
        self.logs.setVisible(path is not None)

    def glance(self):
        """(words, the share of checks that are fine, whether all are) for Settings' tile."""
        told = [tone for _title, _detail, tone in self.results if tone != "neutral"]
        bad = sum(tone in ("warning", "error") for tone in told)
        words = "This PC is fine" if not bad else "1 thing to look at" if bad == 1 else f"{bad} things to look at"
        return words, (len(told) - bad) / len(told) if told else None, not bad

    def problem(self):
        """(words, code) for the first check that isn't fine, or ("", None)."""
        for title, detail, tone in self.results:
            if tone in ("warning", "error"):
                code = "diagnostics_" + "".join(char if char.isalnum() else "_" for char in title.lower())
                return f"{title}: {detail}", code.strip("_")[:64]
        return "", None

    def open_help(self):
        words, code = self.problem()
        self.ctx.open_help(words, code, "diagnostics")

    def report_text(self):
        lines = [f"Sharever Connect {AGENT_VERSION}", "Windows {0} · {2}".format(*windows_version()), ""]
        lines += [f"[{MARKS[tone]}] {title}: {detail}" for title, detail, tone in self.results]
        return "\n".join(lines)

    def technical_text(self):
        """What Report a problem attaches: the checks, and what Connect noted when something went wrong."""
        path = self.log_path()
        problems = event_log.recent_problems(path.parent) if path is not None else []
        return self.report_text() + ("\n\nWhat went wrong lately (UTC)\n" + "\n".join(problems) if problems else "")

    def diagnostic_sources(self):
        """{name in the zip: file}: Connect's logs, the save-copy log and Sharever Network's log."""
        path = self.log_path()
        if path is None:
            return {}
        logs = path.parent
        sources = {}
        for base in (path.name, event_log.FILE):
            for suffix in ("", ".1", ".2"):
                sources[f"connect/{base}{suffix}"] = logs / (base + suffix)
        sources["connect/handover-log.json"] = logs.parent / "state" / "handover" / "handover-log.json"
        try:
            from sharever_network import network_home
            network = Path(network_home())
            sources["network/netd.log"] = network / "netd.log"
            sources["network/netd.log.1"] = network / "netd.log.1"
        except Exception:   # an older or missing Sharever Network package: its log isn't in the zip
            pass
        return sources

    def save_target(self):
        name = "Sharever-diagnostics-" + datetime.now().strftime("%Y%m%d-%H%M") + ".zip"
        start = Path.home() / "Desktop"
        target, _ = QFileDialog.getSaveFileName(self, "Save diagnostics", str((start if start.is_dir() else
                                                                               Path.home()) / name), "Zip (*.zip)")
        return Path(target) if target else None

    def save_diagnostics(self):
        target = self.save_target()
        if target is None:
            return
        sources = {name: path for name, path in self.diagnostic_sources().items()
                   if not name.endswith((".1", ".2")) or path.is_file()}
        self.save.setText("Saving…")
        self.save.setEnabled(False)
        report = self.report_text()
        # On a thread of its own: full logs take a third of a second to read, clean and pack.
        read_later(self, "save diagnostics", lambda: event_log.collect(target, sources, report),
                   lambda _names: self.diagnostics_saved("Saved", target.parent),
                   lambda _error: self.diagnostics_saved("Couldn’t save"))

    def diagnostics_saved(self, words, folder=None):
        self.save.setText(words)
        self.save.setEnabled(True)
        if folder is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def reset_state(self):
        from ..components import confirm
        from .. import save_tools
        crew = getattr(self.ctx, "crew", None)
        if crew is None:
            self.ctx.toast("Nothing to reset", "Hosting isn’t set up on this PC yet.", "info")
            return
        if save_tools.running_here(crew.engine):
            self.ctx.toast("Stop your world first", "A reset never stops a running world.", "warning")
            return
        # build13 feedback: short, friendly words; the details stay in the logs.
        if not confirm(self.window(), "Reset Connect?",
                       "Stops stuck copies and starts Sharever Network again. Your worlds, saves and settings stay.", "Reset"):
            return
        jobs = getattr(crew, "jobs", None)
        link = getattr(getattr(getattr(crew, "sender", None), "transport", None), "link", None)
        ok, text, code = save_tools.reset_all(crew, link=link, worker=getattr(jobs, "worker", None))
        try:
            from ..local import Event
            self.ctx.diagnostics.record(Event.RESET, code=code)   # Recent activity shows it
        except Exception:   # noqa: BLE001
            pass
        self.ctx.toast("Connect was reset" if ok else "Reset didn’t finish",
                       "Everything is fresh again." if ok else "Try again, or send a report from Diagnostics.",
                       "info" if ok else "warning")
        self.rerun()

    def copy_report(self):
        lines = [f"Sharever Connect {AGENT_VERSION}", "Windows {0} · {2}".format(*windows_version()), ""]
        lines += [f"[{MARKS[tone]}] {title}: {detail}" for title, detail, tone in self.results]
        path = self.log_path()
        if path:
            lines += ["", "Recent activity:"]
            lines += [f"{when} {text}" for when, text, _ in recent_events(path, 20)]
        QApplication.clipboard().setText("\n".join(lines))
        self.copy.setText("Copied")
