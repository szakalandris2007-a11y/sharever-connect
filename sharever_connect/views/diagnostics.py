"""Diagnostics: plain-language health checks, recent activity and a shareable report."""

import json
import platform
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QGridLayout, QHBoxLayout, QSystemTrayIcon, QVBoxLayout, QWidget

from .. import event_log
from ..components import TONES, card, button, icon, label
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
    "device_reconnect_required": "This PC needs to sign in again",
    "ark_join": "Opening ARK",
    "ark_launch": "ARK server started",
    "crew_worlds_failed": "Friends’ worlds couldn’t be read",
    "network_backend": "Sharever Network",
    "connect_reset": "Reset Connect state",
}
NETWORK_WORDS = {"ok": "connected to sharever.app", "network": "couldn’t reach sharever.app",
                 "rate_limited": "sharever.app asked to wait a moment", "not_running": "the world isn’t running",
                 "world_not_running": "the world isn’t running", "not_announced": "announcing this PC again",
                 "unauthorized": "this PC needs to sign in again", "forbidden": "not allowed for this world",
                 "server_error": "sharever.app had a problem", "invalid_request": "sharever.app refused a request",
                 "backend": "sharever.app had a problem"}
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
        return f"Reset Connect state: {RESET_WORDS.get(code, 'done')} (code {code})", code in ("X11", "X01")
    if event == "crew_worlds_failed":
        return f"Friends’ worlds couldn’t be read (code {code})", True
    return EVENTS.get(event, "Connect noted something (details in the logs folder)"), event in WARNINGS


def summary_text(results):
    """The header: information rows (neutral) aren't checks; a check that needs attention is named."""
    bad = [title for title, _, tone in results if tone in ("warning", "error")]
    if not bad:
        return "All checks look good."
    return f"{len(bad)} need{'s' if len(bad) == 1 else ''} attention: {', '.join(bad)}."


def world_name(crew, world_id):
    """The world's name from what this PC knows (steps, its own worlds, its copies), or a plain stand-in."""
    log = getattr(crew, "log", None)
    name = log.title(world_id) if log is not None else None
    if not name:
        try:
            import uuid
            key = uuid.UUID(str(world_id)).hex
            world = (getattr(getattr(crew, "engine", None), "worlds", None) or {}).get(key)
            name = getattr(world, "title", None)
        except (ValueError, AttributeError, TypeError):
            name = None
    if not name:
        try:
            name = (crew.store.newest(world_id) or {}).get("title")
        except Exception:   # noqa: BLE001
            name = None
    return name or "Unnamed world"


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
                                 "removed by themselves; Worlds → Backups… can clean up more.",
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
        status = supervisor.status() or {}
    except Exception:   # noqa: BLE001
        status = {}
    state = getattr(supervisor, "state", None) or (status.get("supervisor") or {}).get("state")
    recoveries = list(getattr(supervisor, "recoveries", ()) or ())
    note = f" · {recoveries[-1]}" if recoveries else ""
    if state in ("running", "starting") and status.get("version"):
        from sharever_network.supervisor import REQUIRED_API
        level = status.get("api") or 0
        if level < REQUIRED_API:
            return ("Sharever Network", f"An older version is running ({status['version']}). Reset Connect state "
                    "replaces it. (code N03)", "warning")
        return "Sharever Network", f"Running · {status['version']}{note}", "success"
    if state in ("starting", "restarting"):
        return "Sharever Network", f"Starting…{note}", "neutral"
    if state == "error":
        error = str(getattr(supervisor, "error", "") or "it didn’t start")[:160].rstrip(". ")
        code = "" if "(code N" in error else " (code N01)"
        return "Sharever Network", f"Not running: {error}. Connect tries again by itself.{code}", "warning"
    return "Sharever Network", f"Not running now · starts when a world or a save copy needs it{note}", "neutral"


def handover_check(ctx):
    """("Save copies", detail, tone): whether crew saves reach sharever.app and the crew, or None when crew
    hosting is off."""
    crew = getattr(ctx, "crew", None)
    if crew is None or not getattr(crew, "available", False):
        return None
    from ..handover_log import STEP_WORDS
    log, reports = getattr(crew, "log", None), getattr(crew, "reports", None)
    problem = getattr(reports, "problem", "") if reports is not None else ""
    if problem:
        return "Save copies", problem, "warning"
    worlds = list(getattr(log, "worlds", {}) or {}) if log is not None else []
    for world_id in reversed(worlds):
        last = log.last(world_id)
        earlier = getattr(log, "earlier", None)
        if last is not None and last["step"] == "failed" and not (callable(earlier) and earlier(world_id)):
            name = log.title(world_id) or "A crew world"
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
        return "Save copies", f"{waiting} save report{'s' if waiting > 1 else ''} waiting to reach sharever.app",             "neutral"
    if worlds:
        last = log.last(worlds[-1])
        when = datetime.fromtimestamp(last["at"]).strftime("%H:%M") if last else ""
        words = STEP_WORDS.get(last["step"], last["step"]) if last else ""
        return "Save copies", f"Working · {words}" + (f" at {when}" if when else ""), "success"
    return "Save copies", "No save copied yet", "neutral"


class CheckRow(QWidget):
    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(12)
        self.mark = label("", "body")
        self.mark.setFixedWidth(24)
        self.mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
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
        self.mark.setPixmap(icon(MARK_ICONS[tone], TONES[tone], 18).pixmap(18, 18))
        self.mark.setAccessibleName({"success": "OK", "warning": "Needs attention", "error": "Problem",
                                     "neutral": "Information"}[tone])
        self.setAccessibleName(f"{title}: {detail}")


PRIVATE_OK = "Only friends through Sharever Network can reach it"
PRIVATE_UNKNOWN = "Checked each time a world starts"
PRIVATE_BAD = "Connect couldn’t confirm it’s closed to the internet. Stop the world and start it again"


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
        _, self.summary, actions = header(layout, "Diagnostics", " ", eyebrow="Checks and logs")
        tools = QHBoxLayout()   # what to do with the report: a row of its own, so the title keeps its room
        tools.setSpacing(10)
        self.copy = button("Copy report", self.copy_report, "secondary", "Copy")
        self.copy.setToolTip("Copies a short report without passwords, keys or file paths")
        tools.addWidget(self.copy)
        self.save = button("Save diagnostics", self.save_diagnostics, "secondary", "Download")
        self.save.setToolTip("Saves a zip of Connect’s logs for support. Personal data, passwords and keys are "
                             "removed first.")
        tools.addWidget(self.save)
        self.get_help = button("Get help", self.open_help, "ghost", "Help")
        self.get_help.setToolTip("Look up what these checks found in Help")
        tools.addWidget(self.get_help)
        tools.addStretch()
        again = button("Run checks again", lambda: self.checking.start(self.checks_now), "secondary",
                       "Refresh")
        from .refresh_feedback import RefreshFeedback
        self.checking = RefreshFeedback(again, idle="Run checks again", busy="Checking…", done="Checked just now",
                                        code="L02")
        actions.addWidget(again)
        layout.addLayout(tools)

        checks, checks_layout = card(spacing=0, margins=(0, 4, 0, 4))
        grid = QGridLayout()
        grid.setSpacing(0)
        self.rows = [CheckRow() for _ in range(12)]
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
        self.reset = button("Reset Connect state…", self.reset_state, "link")
        self.reset.setToolTip("Clears stuck copies, sends and steps of every world and starts Sharever Network "
                              "again. Keeps your pairing, settings, saves, backups, mods and server files.")
        top.addWidget(self.reset)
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

    def checks_now(self):
        self.rerun()
        self.checking.finish(None)
        return True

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
                results.append(("Server files", f"Found on {prep.jobs.root.anchor.rstrip(chr(92) + '/')} (verified)" if prep.ready else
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
                            else "Unavailable. Closing the window quits Connect", "success"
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
        handover = handover_check(ctx)
        if handover is not None:
            results.append(handover)
        storage = self.storage_check()
        if storage is not None:
            results.insert(1, storage)
        return results[:12]

    def storage_check(self, now=None):
        """"Saves and backups: 210 MB in total" (0.4.9), read again at most once a minute."""
        import time
        now = time.monotonic() if now is None else now
        cached = getattr(self, "_storage", None)
        if cached is not None and now - cached[0] < 60:
            return cached[1]
        result = storage_line(self.ctx)
        self._storage = (now, result)
        return result

    def refresh(self, *_):
        self.results = self.checks()
        for row_widget, result in zip(self.rows, self.results):
            row_widget.set(*result)
            row_widget.show()
        for row_widget in self.rows[len(self.results):]:
            row_widget.hide()
        self.summary.setText(summary_text(self.results))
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

    def report_text(self):
        lines = [f"Sharever Connect {AGENT_VERSION}", f"Windows {platform.release()} · {platform.machine()}", ""]
        lines += [f"[{MARKS[tone]}] {title}: {detail}" for title, detail, tone in self.results]
        return "\n".join(lines)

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
        try:
            event_log.collect(target, sources, self.report_text())
        except OSError:
            self.save.setText("Couldn’t save")
            return
        self.save.setText("Saved")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.parent)))

    def reset_state(self):
        from ..components import confirm
        from .. import save_tools
        crew = getattr(self.ctx, "crew", None)
        if crew is None:
            self.ctx.toast("Nothing to reset", "Web hosting isn’t set up on this PC.", "info")
            return
        if save_tools.running_here(crew.engine):
            self.ctx.toast("Can’t reset while a world runs", "A world is running on this PC. Save and stop it "
                           "first; a reset never stops a server. (code X11)", "warning")
            return
        if not confirm(self.window(), "Reset Connect state?",
                       "Clears every world’s copies and sends under way, their steps and waiting notes, and starts "
                       "Sharever Network again. Then Connect reads everything again from sharever.app and from "
                       "disk.\n\nYour pairing, settings, saves, backups, packages, mods and server files stay "
                       "as they are.", "Reset"):
            return
        jobs = getattr(crew, "jobs", None)
        link = getattr(getattr(getattr(crew, "sender", None), "transport", None), "link", None)
        ok, text, code = save_tools.reset_all(crew, link=link, worker=getattr(jobs, "worker", None))
        try:
            from ..local import Event
            self.ctx.diagnostics.record(Event.RESET, code=code)   # Recent activity shows it
        except Exception:   # noqa: BLE001
            pass
        self.ctx.toast("Reset Connect state", f"{text} (code {code})", "info" if ok else "warning")
        self.rerun()

    def copy_report(self):
        lines = [f"Sharever Connect {AGENT_VERSION}", f"Windows {platform.release()} · {platform.machine()}", ""]
        lines += [f"[{MARKS[tone]}] {title}: {detail}" for title, detail, tone in self.results]
        path = self.log_path()
        if path:
            lines += ["", "Recent activity:"]
            lines += [f"{when} {text}" for when, text, _ in recent_events(path, 20)]
        QApplication.clipboard().setText("\n".join(lines))
        self.copy.setText("Copied")
