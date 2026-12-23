"""Hosting: the live server, its lifecycle and the controls that matter, technical details folded away."""

import time

import shiboken6

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QPlainTextEdit, QProgressBar, QSizePolicy, QVBoxLayout,
                               QWidget)

from ..command_worker import NEEDS_REVIEW
from ..ark_join import JoinStage
from ..ark_hosting import Phase
from ..ark_process import SERVER_PROCESS
from ..ark_local_protocol import AdminAction, AdminCommand
from ..components import (OneLine, Activity, Collapsible, reveal, Dialog, Meter, Pill, Stepper, WarningBar, button, card, confirm, label, line_edit,
                          set_shown)
from ..pages import WIDE_PAGE, column, header, page
from ..server_preparation import GIB, windows_supported
from .common import WORLDS, save_and_stop, save_now
from .start_steps import STOP_STARTING, STOPPABLE_KINDS, can_stop_start


class PlayersCard(QWidget):
    """Who's in the running world: kick or ban someone, or message everyone. Runs on the server itself."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.running = False
        frame, layout = card(spacing=8, margins=(26, 20, 26, 20))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.addWidget(label("Players", "card-title"))
        top.addStretch()
        self.show_button = button("Show players", self.load, "secondary")
        top.addWidget(self.show_button)
        layout.addLayout(top)
        self.note = label("See who’s playing, kick or ban someone, or send everyone a message.", "small", wrap=True)
        layout.addWidget(self.note)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(4)
        layout.addLayout(self.rows)
        say = QHBoxLayout()
        self.message = line_edit("Message everyone in the world")
        self.message.setMaxLength(200)
        self.message.returnPressed.connect(self.broadcast)
        say.addWidget(self.message, 1)
        self.send = button("Send", self.broadcast, "secondary")
        say.addWidget(self.send)
        layout.addLayout(say)
        self.players = []
        self.hide()

    def set_running(self, running):
        if running != self.running:
            self.running = running
            self.players = []
            self.show_rows()
            self.note.setText("See who’s playing, kick or ban someone, or send everyone a message.")
        set_shown(self, running)

    def run(self, command, done):
        hosting = self.ctx.hosting
        if hosting is None or not hosting.admin(command, done):
            # Refused before it started: the note never stays on "Asking the server…" (0.4.8).
            self.note.setText("The server is busy starting or stopping. Try again in a moment.")
            return False
        return True

    def load(self):
        def done(players, problem):
            if problem:
                self.note.setText(problem)
                return
            self.players = list(players or [])
            self.note.setText(f"{len(self.players)} playing now." if self.players else "Nobody is playing right now.")
            self.show_rows()

        self.note.setText("Asking the server…")
        self.run(AdminCommand(AdminAction.PLAYERS), done)

    def show_rows(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget():
                item.widget().hide()   # gone at once, not after the next paint
                item.widget().deleteLater()
            elif item.layout():
                while item.layout().count():
                    child = item.layout().takeAt(0)
                    if child.widget():
                        child.widget().hide()   # gone at once, not after the next paint
                        child.widget().deleteLater()
        for player in self.players:
            line = QHBoxLayout()
            name = player.get("name") or "Player"
            line.addWidget(OneLine(name, "body"), 1)
            kick = button("Kick", lambda checked=False, p=player: self.act(p, AdminAction.KICK), "ghost")
            kick.setAccessibleName(f"Kick {name}")
            ban = button("Ban", lambda checked=False, p=player: self.act(p, AdminAction.BAN), "ghost")
            ban.setAccessibleName(f"Ban {name}")
            line.addWidget(kick)
            line.addWidget(ban)
            self.rows.addLayout(line)

    def act(self, player, action):
        name = player.get("name") or "this player"
        if action is AdminAction.KICK:
            title, text, word = f"Kick {name}?", "They leave the world now and can join again.", "Kick"
        else:
            title, text, word = f"Ban {name}?", "They leave the world now and can’t join it again.", "Ban"
        if not confirm(self.window(), title, text, word, destructive=action is AdminAction.BAN):
            return

        def done(_, problem):
            if problem:
                self.ctx.toast(f"Couldn’t {word.lower()} {name}", problem, "error")
                return
            self.ctx.toast(f"{name} was {'kicked' if action is AdminAction.KICK else 'banned'}", "", "success")
            self.load()

        self.run(AdminCommand(action, player["steamId"]), done)

    sending = False   # a message is on its way: Send and Enter wait for it (two clicks sent it twice)

    def broadcast(self):
        text = " ".join(self.message.text().split())
        if not text or self.sending:
            return
        try:
            command = AdminCommand(AdminAction.BROADCAST, text)
        except ValueError:
            self.ctx.toast("That message can’t be sent", "Use plain text, up to 200 characters.", "error")
            return

        def done(_, problem):
            self.sending = False
            if shiboken6.isValid(self.send):
                self.send.setEnabled(True)
            if problem:
                self.ctx.toast("Message not sent", problem, "error")
            else:
                if shiboken6.isValid(self.message):
                    self.message.clear()
                self.ctx.toast("Message sent", "Everyone in the world sees it.", "success")

        self.sending = True
        self.send.setEnabled(False)
        if not self.run(command, done):
            self.sending = False
            self.send.setEnabled(True)
from .network import CrewCard, FirewallRow, HandoffCard, TransferList, VisitCard, network_of
from .state import (FIRST_JOIN_NOTE, JOIN_TIP, STEPS, ago, join_elapsed_text, map_name, replica_text,
                    running_transfers_text, size_text, start_eta_text)


def total_memory():
    """This PC's memory in bytes, or None (the Live tab's memory meter)."""
    try:
        import psutil
        return psutil.virtual_memory().total
    except Exception:   # noqa: BLE001 - psutil missing or refused: the meter says it isn't measured
        return None

TIMED_JOIN = (JoinStage.IN_GAME, JoinStage.CHECKING)
TRAFFIC = {"on": "On", "waiting_for_host": "Waiting for the host", "error": "Error"}

LISTENING_TIP = ("The server answered on these addresses when Connect checked from this PC. Friends’ PCs may "
                 "still not reach it, for example because of a router or firewall.")
_PLACES = (("loopback", "This PC"), ("lan", "Home network"), ("sharever", "Sharever Network"))
_MARKS = {"ok": "✓", "unreachable": "✗", "unknown": "?"}


def listening_text(reachability):
    """"This PC ✓ · Home network ✓ · Tailscale ?" from a dict or an object with those attributes."""
    if not reachability:
        return "—"
    read = reachability.get if isinstance(reachability, dict) else lambda key: getattr(reachability, key, None)
    # Non-breaking spaces keep each place and its mark on one line when the column wraps.
    parts = [f"{name} {_MARKS[read(key)]}".replace(" ", " ") for key, name in _PLACES if read(key) in _MARKS]
    return " · ".join(parts) or "—"


# The first start's steps in the order they run (server_preparation's stages by their first words), for
# "Step 2 of 5" (21 Dec: the step's name as the title, one line, one bar, the why behind an (i)).
PREP_STEPS = (
    ("Checking storage", "Checking the server folder", "Checking the latest", "Downloading Steam’s download tool"),
    ("Copying the server files", "Downloading the ARK server", "Preparing the ARK server"),
    ("Installing the server files",),
    ("Checking the downloaded files", "Downloading Windows components"),
    ("Server files verified",),
)
PREP_WHY_TITLE = "Why does it take this long?"
PREP_WHY = ("The first time, Connect downloads ARK’s server from Steam (about 36 GB) and checks every file. After "
            "that, this PC only gets updates. You can keep using your PC as usual.")


def prep_step(stage):
    """(number, count) of a first-start stage, or None for a stage not in the list."""
    for index, starts in enumerate(PREP_STEPS):
        if any(str(stage or "").startswith(start) for start in starts):
            return index + 1, len(PREP_STEPS)
    return None


def prep_line(progress, left=""):
    """"Step 2 of 5 · 62% · about 4–5 min": the step, the share when measured, the time only when measured."""
    parts = []
    step = prep_step(progress.stage) if progress is not None else None
    if step:
        parts.append(f"Step {step[0]} of {step[1]}")
    if progress is not None and progress.total:
        parts.append(f"{100 * max(0, min(progress.total, progress.done or 0)) // progress.total}%")
    if left:
        parts.append(left)
    return " · ".join(parts)


class PrepareCard(QWidget):
    """Download and verify the ARK dedicated server, with honest progress."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        prep = ctx.preparation
        frame, layout = card(spacing=10, margins=(22, 20, 22, 20))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = label("Get this PC ready to host", "section")
        top.addWidget(self.title, 1)
        from ..components import hint
        self.why = hint(f"{PREP_WHY_TITLE}\n\n{PREP_WHY}")
        self.why.setText("i")
        self.why.setAccessibleName(PREP_WHY_TITLE)
        top.addWidget(self.why, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top)
        self.text = label("", "muted", wrap=True)
        layout.addWidget(self.text)
        self.stage = label("", "row-title", wrap=True)
        layout.addWidget(self.stage)
        self.bar = QProgressBar()
        self.bar.setAccessibleName("Server file download progress")
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)
        self.activity = Activity("Server file download in progress")
        layout.addWidget(self.activity)
        self.amount = label("", "small")
        layout.addWidget(self.amount)
        self.result = label("", "error", wrap=True)
        layout.addWidget(self.result)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.start = button("Download server files", lambda: prep.prepare(self.window()), "primary")
        self.start.setToolTip("Downloads the official ARK: Survival Evolved dedicated server from Steam"
                              if windows_supported() else "Hosting needs Windows 10 or 11, 64-bit.")
        self.cancel = button("Cancel", prep.cancel, "secondary")
        self.scan = button("Scan again", prep.scan, "ghost", "Refresh")
        self.locate = button("Find ARK folder…", lambda: prep.choose_installation(self.window()), "ghost")
        for control in (self.start, self.cancel, self.scan, self.locate):
            actions.addWidget(control)
        actions.addStretch()
        layout.addLayout(actions)
        prep.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        prep = self.ctx.preparation
        busy = prep.busy
        progress = prep.progress if busy else None
        self.title.setText((progress.stage if progress else "Downloading server files") if busy else
                           ("Server files are ready" if prep.ready else "Get this PC ready to host"))
        left = prep.left_text() if hasattr(prep, "left_text") else ""
        self.text.setText(prep.inventory_text() if not busy else prep_line(progress, left))
        self.text.setVisible(bool(self.text.text()))
        self.why.setVisible(busy)
        self.stage.setText("")
        self.stage.hide()   # the step's name is the title now
        measured = bool(progress and progress.total)
        self.bar.setVisible(busy and measured)
        self.activity.setVisible(busy and not measured)
        if measured:
            self.bar.setRange(0, 1000)
            self.bar.setValue(max(0, min(1000, 1000 * (progress.done or 0) // progress.total)))
            unit = GIB if progress.total >= GIB else 1024**2
            name = "GB" if unit == GIB else "MB"
            transfer = prep.transfer_text()
            self.amount.setText(f"{(progress.done or 0) / unit:.1f} of {progress.total / unit:.1f} {name} · "
                                f"{100 * (progress.done or 0) // progress.total}%"
                                + (f" · {transfer}" if transfer else ""))
        else:
            self.amount.setText("")
        self.bar.setToolTip(self.amount.text())   # the amount and speed: on the bar, not another line
        self.amount.hide()
        self.result.setText(prep.result if prep.failed else "")
        self.result.setVisible(bool(self.result.text()))
        self.start.setVisible(not busy and not prep.ready)
        self.start.setEnabled(prep.can_prepare)
        self.cancel.setVisible(busy)
        self.cancel.setEnabled(busy and not prep.jobs.cancel.is_set())
        self.scan.setVisible(not busy)
        self.locate.setVisible(not busy and prep.client_found() is False)


class HostingView(QWidget):
    def __init__(self, ctx, embedded=False):
        super().__init__()
        self.ctx = ctx
        self.timed = False
        self.tick = None
        widget, layout = page()
        if embedded:   # the Live tab of a world's page (world_page.WorldPage): its header is the page's
            widget.flush = True
            layout.setContentsMargins(0, 0, 0, 0)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        # Hosting has no sidebar item (an item that came and went moved the whole sidebar): it opens from
        # Home's hero and the running world's row, and goes back to Worlds from here.
        self.back = button("Worlds", lambda: ctx.open_view(WORLDS), "link", "Back")
        self.back.setAccessibleName("Back to Worlds")
        layout.addWidget(self.back, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addSpacing(4)
        self.heading, self.subtitle, actions = header(layout, "Hosting", " ", eyebrow="Hosting")
        if embedded:
            for part in (self.back, self.heading, self.heading.eyebrow, self.subtitle):
                part.hide()
                part.setProperty("embedded", True)
        hosting = ctx.hosting
        if hosting is None or ctx.view is None:
            if ctx.preparation is not None:
                self.subtitle.setText("Download the ARK server files once (about 36 GB), then host worlds for your "
                                      "friends.")
                layout.addWidget(PrepareCard(ctx))
            else:
                self.subtitle.setText("Hosting isn’t available in this build.")
            layout.addStretch()
            return
        self.save = button("Save now", lambda: self.act(lambda: save_now(ctx)), "secondary")
        self.save.setToolTip("Save the world without stopping it")
        self.stop = button("Save and stop", self.stop_world, "secondary")
        self.stop.setToolTip("Save the world, then shut the server down safely")
        from .mods import join_own
        self.join = button("Join world", lambda checked=False: join_own(ctx), "primary", "Play")
        self.join.setToolTip(JOIN_TIP)
        # While ARK still loads, Save and stop can't work yet (ARK takes no save command before it is
        # ready): this ends the start. Nothing was played, so nothing is lost.
        self.stop_start = button("Cancel start", self.stop_starting, "secondary")
        self.stop_start.setToolTip("End this start. The world’s last save stays as it is.")
        for control in (self.save, self.stop, self.stop_start, self.join):
            actions.addWidget(control)

        # Mossort's warning bar: what happened, its code and the next step (Get help).
        self.problem_box = WarningBar("Get help", self.open_help)
        self.problem = self.problem_box.text
        self.get_help = self.problem_box.next
        self.get_help.setToolTip("Look this problem up in Help")
        problem_actions = self.problem_box.extra
        self.emergency = button("End server without saving…", self.end_world, "quiet-danger")
        problem_actions.addWidget(self.emergency)
        # Nothing runs any more: the note only says how the last server ended. Dismiss puts it away (0.4.8).
        self.dismiss = button("Dismiss", lambda: self.act(self.ctx.hosting.dismiss_note), "link")
        self.dismiss.setToolTip("Hide this note. Nothing is running.")
        problem_actions.addWidget(self.dismiss)
        problem_actions.addStretch()
        layout.addWidget(self.problem_box)

        # Sharever Network ---------------------------------------------------------------------
        self.firewall_row = FirewallRow(ctx)
        layout.addWidget(self.firewall_row)
        self.visit = VisitCard(ctx)
        layout.addWidget(self.visit)

        self.handoff = HandoffCard(ctx)
        layout.addWidget(self.handoff)

        # Lifecycle ----------------------------------------------------------------------------
        self.state_card, state_layout = card(spacing=12, margins=(26, 22, 26, 22))
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(label("Lifecycle", "card-title"))
        self.pill = Pill("Stopped")
        top.addWidget(self.pill)
        top.addStretch()
        self.last_save = label("", "small")
        top.addWidget(self.last_save)
        state_layout.addLayout(top)
        self.stepper = Stepper(STEPS)
        state_layout.addWidget(self.stepper)
        self.activity = Activity("Server step in progress")
        state_layout.addWidget(self.activity)
        self.eta = label("", "small")
        self.eta.setAccessibleName("Start time")
        state_layout.addWidget(self.eta)
        self.message = label("", "muted", wrap=True)
        state_layout.addWidget(self.message)
        self.web_bar = QProgressBar()
        self.web_bar.setTextVisible(False)
        self.web_bar.setAccessibleName("Sharever web request progress")
        state_layout.addWidget(self.web_bar)
        self.join_text = label("", "row-title", wrap=True)
        state_layout.addWidget(self.join_text)
        self.join_elapsed = label("", "small")
        state_layout.addWidget(self.join_elapsed)
        self.join_note = label(FIRST_JOIN_NOTE, "small", wrap=True)
        state_layout.addWidget(self.join_note)
        self.cancel_join = button("Stop checking", hosting.cancel_join, "ghost")
        state_layout.addWidget(self.cancel_join, 0, Qt.AlignmentFlag.AlignLeft)
        self.copying = label("", "small", wrap=True)
        self.copying.setAccessibleName("World copies")
        state_layout.addWidget(self.copying)
        layout.addWidget(self.state_card)

        # Idle --------------------------------------------------------------------------------
        self.idle, idle_layout = card(spacing=8, margins=(22, 20, 22, 20))
        idle_layout.addWidget(label("No world running right now", "section"))
        idle_layout.addWidget(label("Pick a world to start it on this PC. Friends can join once it’s "
                                    "running.", "muted", wrap=True))
        idle_layout.addSpacing(4)
        idle_layout.addWidget(button("Choose a world", lambda: ctx.open_view(WORLDS), "primary"),
                              0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.idle)

        self.prepare = PrepareCard(ctx) if ctx.preparation is not None else None
        if self.prepare:
            layout.addWidget(self.prepare)

        # Live numbers ------------------------------------------------------------------------
        self.live = QWidget()
        # Never taller than its cards: spare height goes below the page, not into an empty Players card.
        self.live.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        grid = QGridLayout(self.live)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(12)
        players, players_layout = card(spacing=6, margins=(26, 22, 26, 22))
        players_layout.addWidget(label("Players online", "card-title"))
        self.players = label("—", "hero")
        self.players.setAccessibleName("Players online")
        players_layout.addWidget(self.players)
        self.players_note = label("", "small", wrap=True)
        players_layout.addWidget(self.players_note)
        players_layout.addStretch()
        self.players_card = players
        grid.addWidget(players, 0, 0)
        resources, resources_layout = card(spacing=8, margins=(26, 22, 26, 22))
        resources_layout.addWidget(label("This PC", "card-title"))
        self.meters = {}
        for name, tip in (("CPU", "How much of your PC’s processor (CPU) the server uses"),
                          ("Memory", "Memory used by the server"),
                          ("Disk", "Free space where server files are stored")):
            line = QHBoxLayout()
            title = OneLine(name, "body")
            title.setToolTip(tip)
            line.addWidget(title)
            line.addStretch()
            value = label("", "mono")
            line.addWidget(value)
            resources_layout.addLayout(line)
            meter = Meter()
            resources_layout.addWidget(meter)
            self.meters[name] = (value, meter)
        self.process_name = label(f"In Task Manager: {SERVER_PROCESS}", "small", wrap=True)
        self.process_name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.process_name.setToolTip("The ARK server runs as a separate program. Ending it in Task Manager "
                                     "stops the server without saving.")
        resources_layout.addWidget(self.process_name)
        # ARK runs without a console window (0.4.8: "Show server console" found none); its own log
        # shows what it is doing, live.
        self.console = button("Open server log", self.open_log, "link")
        self.console.setToolTip("See what ARK is doing, as it writes it")
        resources_layout.addWidget(self.console, 0, Qt.AlignmentFlag.AlignLeft)
        self.resources = resources
        grid.addWidget(resources, 0, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        layout.addWidget(self.live)
        # The hosted world's mods (0.4.9): the website's list, and what's in the server's Mods folder.
        self.mods_card, mods_layout = card(spacing=6, margins=(26, 20, 26, 20))
        from .mods import ModsPanel
        self.mods_panel = ModsPanel(ctx)
        mods_layout.addWidget(self.mods_panel)
        layout.addWidget(self.mods_card)
        self.roster = PlayersCard(ctx)
        layout.addWidget(self.roster)
        self.crew = CrewCard(ctx)
        layout.addWidget(self.crew)

        # Technical details -------------------------------------------------------------------
        body = QWidget()
        self.details = QGridLayout(body)
        self.details.setHorizontalSpacing(24)
        self.details.setVerticalSpacing(12)
        self.detail_values = {}
        for index, name in enumerate(("Map", "Server name in ARK", "Game port", "Query port",
                                      "Listening on", "Server folder", "Network game sessions",
                                      "Network game traffic", "Crew copies")):
            cell = QVBoxLayout()
            cell.setSpacing(3)
            caption = OneLine(name, "caption")
            cell.addWidget(caption)
            value = label("—", "mono", wrap=True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if name == "Listening on":
                caption.setToolTip(LISTENING_TIP)
                value.setToolTip(LISTENING_TIP)
            cell.addWidget(value)
            self.details.addLayout(cell, index // 3, index % 3)
            self.detail_values[name] = value
        self.copies = QWidget()
        copies_layout = QVBoxLayout(self.copies)
        copies_layout.setContentsMargins(0, 4, 0, 0)
        copies_layout.setSpacing(8)
        copies_layout.addWidget(label("Copies", "caption"))
        self.copy_list = TransferList(ctx)
        copies_layout.addWidget(self.copy_list)
        self.details.addWidget(self.copies, 3, 0, 1, 3)
        for column in range(3):
            self.details.setColumnStretch(column, 1)
        self.technical = Collapsible("Technical details", body)
        layout.addWidget(self.technical)
        self.split_columns(layout)
        layout.addStretch()

        self.error = ""
        hosting.changed.connect(self.refresh)
        hosting.completed.connect(self.completed)
        if ctx.preparation is not None:
            ctx.preparation.changed.connect(self.refresh)
        self.clock = QTimer(self)
        self.clock.setInterval(30_000)
        self.clock.timeout.connect(self.refresh)
        # Only while on screen (redesign phase 7: no UI timers in the tray); a page shown after a longer break
        # refreshes at once (pause_clock / resume_clock).
        self.hidden_at = None
        # Ticks the elapsed times once a second, only while this page is on screen and something is timed.
        self.tick = QTimer(self)
        self.tick.setInterval(1000)
        self.tick.timeout.connect(self.update_elapsed)
        self.refresh()

    # Wide window (redesign phase 4) ---------------------------------------------------------------
    def split_columns(self, layout):
        """The server's state, mods, players and details on the left; at WIDE_PAGE and wider, the live numbers
        (players online, This PC) and the crew beside them. Cards are only moved, never rebuilt."""
        moving = [w for w in (self.state_card, self.idle, self.prepare, self.live, self.mods_card, self.roster,
                              self.crew, self.technical) if w is not None]
        for widget in moving:
            layout.removeWidget(widget)
        self.left, self.left_column = column(16)
        self.right, self.right_column = column(16)
        for widget in moving:
            self.left_column.addWidget(widget)
        self.right_column.addStretch()
        row = QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(self.left, 3, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.right, 2, Qt.AlignmentFlag.AlignTop)
        self.right.hide()
        layout.addLayout(row)
        self.wide = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "right"):
            self.arrange(self.width() >= WIDE_PAGE)

    def arrange(self, wide):
        if wide == self.wide:
            return
        self.wide = wide
        grid, left, right = self.live.layout(), self.left_column, self.right_column
        if wide:
            for index, widget in enumerate((self.players_card, self.resources)):
                grid.removeWidget(widget)
                right.insertWidget(index, widget)
            left.removeWidget(self.crew)
            right.insertWidget(2, self.crew)
        else:
            for widget in (self.players_card, self.resources, self.crew):
                right.removeWidget(widget)
            grid.addWidget(self.players_card, 0, 0)
            grid.addWidget(self.resources, 0, 1)
            left.insertWidget(left.indexOf(self.technical), self.crew)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.resume_clock()
        self.sync_tick()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.pause_clock()
        self.sync_tick()

    def resume_clock(self):
        clock = getattr(self, "clock", None)
        if clock is None or clock.isActive():
            return
        hidden = self.hidden_at
        self.hidden_at = None
        clock.start()
        if hidden is not None and time.monotonic() - hidden >= clock.interval() / 1000:
            self.refresh()   # its "ago" words may have aged while nobody looked

    def pause_clock(self):
        clock = getattr(self, "clock", None)
        if clock is not None and clock.isActive():
            clock.stop()
            self.hidden_at = time.monotonic()

    def sync_tick(self):
        if self.tick is None:
            return
        if self.timed and self.isVisible():
            if not self.tick.isActive():
                self.tick.start()
        else:
            self.tick.stop()

    def update_elapsed(self):
        view, hosting = self.ctx.view, self.ctx.hosting
        if view is None or hosting is None:
            return
        word = view.status()[0]
        self.eta.setText(start_eta_text(view.evidence) if word == "Starting" else "")
        self.eta.setVisible(bool(self.eta.text()))
        stage = hosting.join_stage
        self.join_elapsed.setText(join_elapsed_text(hosting) if stage in TIMED_JOIN else "")
        self.join_elapsed.setVisible(bool(self.join_elapsed.text()))

    def act(self, operation):
        self.error = ""
        operation()
        self.refresh()

    def completed(self, worlds, error, action):
        if action or error:
            self.error = error
            self.poll_error = bool(error) and not action
            self.refresh()
        elif self.error and getattr(self, "poll_error", False):
            # A poll said what went wrong and the next one went fine: the line goes too. A step the player
            # asked for keeps its error until the next step (a poll that goes fine doesn't undo it).
            self.error = ""
            self.poll_error = False
            self.refresh()

    def stop_world(self):
        title = self.ctx.view.world_title() or "this world"
        if confirm(self.window(), f"Stop {title}?",
                   "Connect saves your world first, then shuts the server down. Everyone playing will be disconnected.",
                   "Save and stop"):
            self.act(lambda: save_and_stop(self.ctx))

    def stop_starting(self):
        title = self.ctx.view.world_title() or "this world"
        if confirm(self.window(), f"Cancel starting {title}?", STOP_STARTING, "Cancel start", destructive=True):
            if self.ctx.notifier is not None:
                self.ctx.notifier.expect_stop()
            self.act(self.ctx.hosting.stop_starting)

    def open_log(self):
        ServerLogDialog(self.window(), self.ctx.hosting).exec()

    def end_world(self):
        if confirm(self.window(), "End the server without saving?",
                   "Progress since the last save may be lost. Try Save and stop first if the server responds.",
                   "End server", destructive=True):
            if self.ctx.notifier is not None:
                self.ctx.notifier.expect_stop()
            self.act(self.ctx.hosting.emergency_stop)

    def problem_code(self):
        view = self.ctx.view
        word = view.status()[0] if view is not None else ""
        return "hosting_" + ("error" if self.error else word.lower().replace(" ", "_"))

    def open_help(self):
        self.ctx.open_help(self.problem.text(), self.problem_code(), "hosting")

    def refresh(self, *_):
        ctx = self.ctx
        hosting, view = ctx.hosting, ctx.view
        if hosting is None or view is None:
            return
        evidence = view.evidence
        word, tone, step = view.status()
        running = view.running
        busy = hosting.busy
        prep = ctx.preparation
        preparing = prep is not None and prep.busy
        ready = prep is None or prep.ready

        title = view.world_title() if running or (busy and evidence.world) else "Hosting"
        self.heading.setText(title or "Hosting")
        self.heading.eyebrow.setText(("LIVE ON THIS PC" if word == "Hosting" else word.upper()) if running or busy
                                     else "HOSTING")
        if running:
            # One sentence, as on the world's row (redesign phase 4): "The Island · Running on this PC ·
            # 3 players · saved 4 min ago".
            sentence = view.sentence() if hasattr(view, "sentence") else "Hosted on this PC"
            self.subtitle.setText(f"{map_name(evidence.map)} · {sentence}")
        elif preparing:
            self.subtitle.setText("Downloading the ARK server files to this PC (about 36 GB, usually 10–15 "
                                  "minutes).")
        elif not ready:
            self.subtitle.setText("Download the ARK server files once (about 36 GB), then host worlds for your "
                                  "friends.")
        else:
            self.subtitle.setText("Start a world from Worlds and keep an eye on it here.")

        controllable = view.can_control() and not busy
        loading = can_stop_start(hosting) or (running and word == "Starting")
        for control in (self.save, self.stop):
            control.setVisible(running and not loading)
            control.setEnabled(controllable)
        self.stop_start.setVisible(loading)
        # A web start keeps "busy" on for as long as it waits; ending it is what this button is for (23 Dec: grey).
        self.stop_start.setEnabled(not busy or getattr(hosting, "web_kind", None) in STOPPABLE_KINDS)
        # Not while ARK still loads: a join then only fails (build13 feedback: Join world showed beside
        # Cancel start).
        self.join.setVisible(evidence.join_target is not None and not loading)
        self.join.setEnabled(not busy and not hosting.joining)

        problem = self.error or (evidence.message if word == "Needs attention" else "")
        self.problem_box.set_problem(problem, self.problem_code() if problem else None)
        reveal(self.problem_box, bool(problem))   # folds in and out: the cards below slide, never jump
        self.emergency.setVisible(running and word == "Needs attention" and not loading)
        self.dismiss.setVisible(not running and not busy and evidence.phase is Phase.CRASHED
                                and hasattr(hosting, "dismiss_note"))
        self.emergency.setEnabled(not busy)

        active = running or busy or preparing or word in ("Starting", "Saving", "Stopping")
        reveal(self.state_card, active or word in ("Needs attention", "Checking"))
        self.pill.set(word, tone)
        self.stepper.set_current(step, "warning" if tone == "warning" else "success")
        self.message.setText(view.message())
        self.message.setVisible(bool(self.message.text()))
        # The subtitle's sentence already says when it last saved; the card says it only when that doesn't.
        said = "· saved " in self.subtitle.text()
        self.last_save.setText(f"Last save {ago(evidence.saved_at).lower()}" if running and not said else "")
        web = hosting.web_progress
        notice = (web.stage + (f" · {web.detail}" if web.detail else "")) if web else hosting.web_notice
        if notice == NEEDS_REVIEW and word in ("Starting", "Preparing"):
            # The start is still under way here: its own steps are the truth. The note comes back only if it
            # ends without the world up (it is cleared once the world answers).
            notice = ""
        if notice and notice != self.message.text():
            self.message.setText(notice)
            self.message.setVisible(True)
        self.web_bar.setVisible(web is not None)
        if web is not None and web.total:
            self.web_bar.setRange(0, 1000)
            self.web_bar.setValue(max(0, min(1000, 1000 * (web.done or 0) // web.total)))
        else:
            self.web_bar.setRange(0, 0)
        stage = hosting.join_stage
        target = hosting.join_target
        self.join_text.setText("" if stage is None else stage.text(target) if target is not None else stage.message)
        self.join_text.setVisible(stage is not None)
        self.cancel_join.setVisible(hosting.joining)
        # The stage text may already say that a first join is slow; say it once.
        self.join_note.setVisible(stage in TIMED_JOIN and "frozen" not in self.join_text.text())
        self.activity.setVisible(word in ("Starting", "Saving", "Stopping") or hosting.joining)
        self.timed = word == "Starting" or hosting.joining or stage in TIMED_JOIN
        self.update_elapsed()
        self.sync_tick()

        reveal(self.idle, not active and ready and word in ("Stopped",))
        if self.prepare:
            reveal(self.prepare, preparing or not ready)

        wide = getattr(self, "wide", False)
        self.live.setVisible(running and not wide)
        self.players_card.setVisible(running)
        self.resources.setVisible(running)
        hosted_id = None
        if (running or busy) and evidence.world:
            engine = getattr(hosting, "engine", None)
            hosted = view.world() or (engine.worlds.get(evidence.world) if engine is not None else None)
            if hosted is not None and getattr(hosted, "studio", False):
                import uuid
                try:
                    hosted_id = str(uuid.UUID(hex=hosted.key))
                except (TypeError, ValueError):
                    hosted_id = None
        reveal(self.mods_card, hosted_id is not None)
        if hosted_id is not None:
            self.mods_panel.set_world(hosted_id, title or "this world")
        self.roster.set_running(running and hasattr(hosting, "admin"))
        self.console.setVisible(hasattr(hosting, "server_log"))
        if running:
            self.players.setText(view.players_text())
            self.players_note.setText("Counted by the server itself." if evidence.query_verified
                                      else "Waiting for the server to answer.")
            cpu_text, cpu = view.cpu_text()
            memory_text, memory = view.memory_text(total_memory())
            self.meters["CPU"][0].setText(cpu_text)
            self.meters["CPU"][1].set_value(cpu)
            self.meters["Memory"][0].setText(memory_text)
            self.meters["Memory"][1].set_value(memory)
            free = prep.free_bytes_shown() if prep is not None else None
            self.meters["Disk"][0].setText(f"{size_text(free)} free" if free is not None else "Unknown")
            self.meters["Disk"][1].set_value(None)

        self.firewall_row.refresh()
        self.visit.refresh()
        self.crew.refresh()
        self.handoff.refresh()
        if hasattr(self, "right"):
            self.right.setVisible(wide and any(widget.isVisibleTo(self.right) for widget in
                                               (self.players_card, self.resources, self.crew)))

        # World copies: the handoff card lists them while a handover is on; otherwise Technical details does.
        handing_off = ctx.handoff is not None and ctx.handoff.active()
        copies = [] if handing_off else self.copy_list.refresh()
        self.copy_list.setVisible(bool(copies))
        self.copies.setVisible(bool(copies))
        moving = [] if handing_off or ctx.transfers is None else ctx.transfers.moving()
        self.copying.setText(running_transfers_text(moving))
        self.copying.setVisible(bool(moving))

        target = evidence.join_target or hosting.join_target
        network = network_of(ctx)
        shared = network.host if network is not None else None
        reveal(self.technical, running or target is not None or bool(copies))
        values = {
            "Map": map_name(evidence.map) if evidence.map else "—",
            "Server name in ARK": target.session if target else "—",
            "Game port": f"{target.game_port} UDP" if target else (str(evidence.local_port) if evidence.local_port else "—"),
            "Query port": f"{target.query_port} UDP" if target else (str(evidence.local_query_port)
                                                                     if evidence.local_query_port else "—"),
            "Listening on": listening_text(getattr(evidence, "reachability", None)),
            "Server folder": str(prep.jobs.root) if prep is not None else "—",
            "Network game sessions": str(shared.active_game_sessions) if shared is not None else "—",
            "Network game traffic": TRAFFIC.get(shared.game_traffic, "—") if shared is not None else "—",
            "Crew copies": replica_text(*ctx.handoff.replica()) or "—" if ctx.handoff is not None else "—",
        }
        for name, value in values.items():
            self.detail_values[name].setText(value)


class ServerLogDialog(Dialog):
    """ARK's own log for the world running here, refreshed every two seconds, passwords hidden."""

    def __init__(self, parent, hosting):
        super().__init__(parent, "Server log", "What ARK writes while it runs. Passwords are hidden.",
                         confirm="Close", cancel=None)
        self.setMinimumWidth(640)
        self.MAX_WIDTH = 900
        self.hosting = hosting
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setMinimumHeight(360)
        self.text.setAccessibleName("Server log")
        self.body.addWidget(self.text)
        self.shown = None
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.reload)
        self.timer.start()
        self.reload()

    def reload(self):
        try:
            text = self.hosting.server_log() or (
                "ARK writes its log when the server stops, so it’s empty while the world runs or loads. "
                "The start card shows how loading is going.")
        except Exception as error:   # noqa: BLE001  shown as words, never a crash
            text = str(error) or "Couldn’t read the server log."
        if text == self.shown:
            return
        bar = self.text.verticalScrollBar()
        at_end = self.shown is None or bar.value() >= bar.maximum() - 4   # follow the end unless scrolled up
        self.shown = text
        self.text.setPlainText(text)
        if at_end:
            bar.setValue(bar.maximum())
