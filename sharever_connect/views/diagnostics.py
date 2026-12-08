"""Diagnostics: plain-language health checks, recent activity and a shareable report."""

import json
import platform
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QSystemTrayIcon, QVBoxLayout, QWidget

from ..components import TONES, card, button, label
from ..device_protocol import AGENT_VERSION
from ..device_session import ConnectionState
from ..pages import header, page
from ..server_preparation import MIN_FREE, windows_supported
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
    "device_reconnect_required": "This PC needs to be linked again",
    "ark_join": "Opening ARK",
}
WARNINGS = {"preferences_read_failed", "preferences_write_failed", "web_open_failed", "host_status_unavailable",
            "device_connection_lost", "device_reconnect_required"}
MARKS = {"success": "✓", "warning": "!", "error": "×", "neutral": "·"}


def recent_events(path, limit=8):
    try:
        with open(path, encoding="utf-8") as source:
            lines = deque(source, maxlen=limit)
    except OSError:
        return []
    events = []
    for line in reversed(lines):
        try:
            data = json.loads(line)
            when = datetime.fromisoformat(data["at"]).astimezone()
            events.append((when.strftime("%H:%M"), EVENTS.get(data["event"], data["event"]),
                           data["event"] in WARNINGS))
        except (ValueError, KeyError, TypeError):
            continue
    return events


def handover_check(ctx):
    """("Save handover", detail, tone): whether crew saves reach sharever.app and the crew, or None when crew
    hosting is off."""
    crew = getattr(ctx, "crew", None)
    if crew is None or not getattr(crew, "available", False):
        return None
    from ..handover_log import STEP_WORDS
    log, reports = getattr(crew, "log", None), getattr(crew, "reports", None)
    problem = getattr(reports, "problem", "") if reports is not None else ""
    if problem:
        return "Save handover", problem, "warning"
    worlds = list(getattr(log, "worlds", {}) or {}) if log is not None else []
    for world_id in reversed(worlds):
        last = log.last(world_id)
        if last is not None and last["step"] == "failed":
            name = log.title(world_id) or "A crew world"
            return "Save handover", f"{name}: {last['detail']}", "warning"
    if log is not None and log.live:
        return "Save handover", "A save is on its way right now", "neutral"
    waiting = len(reports.pending()) if reports is not None else 0
    if waiting:
        return "Save handover", f"{waiting} save report{'s' if waiting > 1 else ''} waiting to reach sharever.app",             "neutral"
    if worlds:
        last = log.last(worlds[-1])
        when = datetime.fromtimestamp(last["at"]).strftime("%H:%M") if last else ""
        words = STEP_WORDS.get(last["step"], last["step"]) if last else ""
        return "Save handover", f"Working · {words}" + (f" at {when}" if when else ""), "success"
    return "Save handover", "Nothing handed over yet", "neutral"


class CheckRow(QWidget):
    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(12)
        self.mark = label("", "body")
        self.mark.setFixedWidth(24)
        layout.addWidget(self.mark)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label("", "row-title", wrap=True)
        self.detail = label("", "small", wrap=True)
        words.addWidget(self.title)
        words.addWidget(self.detail)
        layout.addLayout(words, 1)

    def set(self, title, detail, tone):
        self.title.setText(title)
        self.detail.setText(detail)
        self.mark.setText(MARKS[tone])
        self.mark.setStyleSheet(f"color: {TONES[tone]}; font-size: 15px; font-weight: 600;")
        self.setAccessibleName(f"{title}: {detail}")


PRIVATE_OK = "Only friends through Sharever Network can reach it"
PRIVATE_UNKNOWN = "Checked each time a world starts"
PRIVATE_BAD = "Connect couldn’t confirm it’s closed to the internet. Stop the world and start it again"


def privacy_check(ctx):
    """("Private world", ...): the running server's ports answer only Sharever Network (ark_firewall)."""
    engine = getattr(getattr(ctx, "hosting", None), "engine", None)
    if engine is None or not hasattr(engine, "protection_ok"):
        return None
    if getattr(engine, "run", None) is None:
        return ("Private world", PRIVATE_UNKNOWN, "neutral")
    return ("Private world", PRIVATE_OK, "success") if engine.protection_ok is True else (
        "Private world", PRIVATE_BAD, "warning")


class DiagnosticsView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        _, self.summary, actions = header(layout, "Diagnostics", " ")
        self.copy = button("Copy report", self.copy_report, "secondary", "Copy")
        self.copy.setToolTip("Copies a short report without passwords, keys or file paths")
        actions.addWidget(self.copy)
        self.get_help = button("Get help", self.open_help, "ghost", "Help")
        self.get_help.setToolTip("Look up what these checks found in Help")
        actions.addWidget(self.get_help)
        actions.addWidget(button("Run checks again", self.rerun, "secondary", "Refresh"))

        checks, checks_layout = card(spacing=0, margins=(0, 4, 0, 4))
        grid = QGridLayout()
        grid.setSpacing(0)
        self.rows = [CheckRow() for _ in range(10)]
        for index, item in enumerate(self.rows):
            grid.addWidget(item, index // 2, index % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        checks_layout.addLayout(grid)
        layout.addWidget(checks)

        activity, activity_layout = card(spacing=6, margins=(18, 14, 18, 16))
        top = QHBoxLayout()
        top.addWidget(label("Recent activity", "group"))
        top.addStretch()
        self.logs = button("Open logs folder", self.open_logs, "link")
        top.addWidget(self.logs)
        activity_layout.addLayout(top)
        self.events = label("", "mono", wrap=True)
        activity_layout.addWidget(self.events)
        layout.addWidget(activity)
        layout.addStretch()
        self.results = []

        for source in (ctx.hosting, ctx.preparation):
            if source is not None:
                source.changed.connect(self.refresh)
        if ctx.device is not None:
            ctx.device.changed.connect(lambda *_: self.refresh())
        self.refresh()

    def log_path(self):
        sink = getattr(self.ctx.diagnostics, "sink", None)
        name = getattr(sink, "baseFilename", None)
        return Path(name) if name else None

    def open_logs(self):
        path = self.log_path()
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def rerun(self):
        if self.ctx.preparation is not None:
            self.ctx.preparation.scan()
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
            results.append(("ARK: Survival Evolved",
                            "Checking…" if found is None else ("Found in Steam" if found else
                                                               "Not found. Install it in Steam or locate it in Settings"),
                            "neutral" if found is None else ("success" if found else "warning")))
            if prep.busy:
                results.append(("Server files", "Downloading now", "warning"))
            else:
                results.append(("Server files", "Verified and ready" if prep.ready else "Not downloaded yet",
                                "success" if prep.ready else "neutral"))
            free = prep.free_bytes()
            if free is None:
                results.append(("Free space", "Couldn’t check the storage drive", "warning"))
            else:
                enough = free >= MIN_FREE or prep.ready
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
                            else "Unavailable. Closing the window quits Connect", "success"
                            if QSystemTrayIcon.isSystemTrayAvailable() else "warning"))
        privacy = privacy_check(ctx)
        if privacy is not None:
            results.append(privacy)
        handover = handover_check(ctx)
        if handover is not None:
            results.append(handover)
        return results[:10]

    def refresh(self, *_):
        self.results = self.checks()
        for row_widget, result in zip(self.rows, self.results):
            row_widget.set(*result)
            row_widget.show()
        for row_widget in self.rows[len(self.results):]:
            row_widget.hide()
        passed = sum(tone == "success" for _, _, tone in self.results)
        self.summary.setText(f"{passed} of {len(self.results)} checks look good.")
        path = self.log_path()
        events = recent_events(path) if path else []
        self.events.setText("\n".join(f"{when}   {text}" for when, text, _ in events) or "No activity recorded yet.")
        self.logs.setVisible(path is not None)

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

    def copy_report(self):
        lines = [f"Sharever Connect {AGENT_VERSION}", f"Windows {platform.release()} · {platform.machine()}", ""]
        lines += [f"[{MARKS[tone]}] {title}: {detail}" for title, detail, tone in self.results]
        path = self.log_path()
        if path:
            lines += ["", "Recent activity:"]
            lines += [f"{when} {text}" for when, text, _ in recent_events(path, 20)]
        QApplication.clipboard().setText("\n".join(lines))
        self.copy.setText("Copied")
