"""Hosting: the live server, its lifecycle and the controls that matter, technical details folded away."""

import time

import shiboken6

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QPlainTextEdit, QProgressBar, QVBoxLayout,
                               QWidget)

from ..command_worker import NEEDS_REVIEW
from ..ark_join import JoinStage
from ..ark_hosting import Phase
from ..ark_process import SERVER_PROCESS
from ..ark_local_protocol import UNANSWERED, AdminAction, AdminCommand
from ..components import (LARGE, OneLine, Activity, FoldCard, reveal, Dialog, WarningBar, button, card, confirm, label,
                          line_edit, set_shown)
from ..free_memory import FreeMemory
from ..page_trail import go_up
from ..pages import header, page
from ..words import saved_together
from ..server_preparation import GIB, windows_supported
from .common import WORLDS, save_and_stop, save_now
from .live_parts import Glance, spent
from .parts import face
from .server_commands import Kind, ServerCommands, role_here
from .world_dialog import world_picture
from .start_steps import STOP_STARTING, STOPPABLE_KINDS, can_stop_start, current_step

NO_ANSWER = "No answer from ARK"
MANAGE_UNKNOWN = "Connect hasn’t heard from Sharever yet whether you can kick, ban or message players here."
MANAGE_OTHER = "You can’t kick, ban or message players here. The world’s creator can allow it on its People tab."
PAIR = 740           # px from which Wild creatures and Time of day stand beside each other
PLAYERS_EVERY = 15   # seconds between two looks at who plays, while the card is on screen


class PlayersCard(QWidget):
    """Who's in the running world: kick or ban someone, or message everyone. Runs on the server itself. The list comes
    by itself, and the card is there only while somebody plays (the tile above says "Nobody playing")."""

    def __init__(self, ctx, clock=time.monotonic):
        super().__init__()
        self.ctx, self.clock = ctx, clock
        self.running = False
        self.count = None     # how many the server says play
        self.asked = None     # (when, how many played) of the last question to the server
        self.manages = None   # whether the player here may kick, ban and message (may_manage)
        frame, layout = card(spacing=10, margins=(20, 16, 20, 20))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        layout.addWidget(label("Playing now", "row-heading"))
        self.note = label("", "small", wrap=True)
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
        self.why = label("", "small", wrap=True)   # why there is no Kick, Ban or message
        layout.addWidget(self.why)
        self.players = []
        self.tell("")
        self.hide()

    def tell(self, words):
        """One line in place of the list: the server is busy, or didn't answer."""
        self.note.setText(words)
        set_shown(self.note, bool(words))

    def set_running(self, running, count):
        """``running``: the world is up and answers. ``count``: how many play, None when that isn't known."""
        manages = self.may_manage()
        if (running, manages) != (self.running, self.manages):
            if running != self.running:
                self.players, self.asked = [], None
                self.tell("")
            self.running, self.manages = running, manages
            self.show_rows()
            self.why.setText("" if manages else MANAGE_UNKNOWN if manages is None else MANAGE_OTHER)
            set_shown(self.why, bool(self.why.text()))
            for control in (self.message, self.send):
                set_shown(control, manages is True)
        self.count = count
        if not running or count == 0:
            self.players = []
            self.show_rows()
            self.tell("")
        elif count:
            self.look()
        self.sync()

    def sync(self):
        """There while somebody plays and there is a list, or a reason why there is none."""
        reveal(self, self.running and bool(self.count) and bool(self.players or self.note.text()))

    def look(self):
        """Ask who plays: at once when that number changed, else every PLAYERS_EVERY seconds on screen."""
        page = self.parentWidget()
        if self.asked is not None and self.asked[1] == self.count and (
                self.clock() - self.asked[0] < PLAYERS_EVERY or page is None or not page.isVisible()):
            return
        self.asked = (self.clock(), self.count)
        self.load()

    def key(self):
        return getattr(getattr(self.ctx.hosting, "evidence", None), "world", None)

    def may_manage(self):
        """True for a local world and for a web world's owner and admins (as on its People tab), None while
        Connect doesn't know."""
        role = role_here(self.ctx, self.key())
        return None if role is None else role in ("owner", "admin")

    def run(self, command, done):
        hosting = self.ctx.hosting
        if hosting is None or not hosting.admin(command, done):
            self.asked = None   # refused before it started: asked again with the next refresh
            return False
        return True

    def load(self):
        def done(players, problem):
            if not shiboken6.isValid(self) or not self.running:
                return
            found = list(players or [])
            if problem and self.players:
                return          # the list there stays until the server answers again
            if not problem and found != self.players:
                self.players = found
                self.show_rows()
            self.tell(problem or "")
            self.sync()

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
            line.setSpacing(12)
            name = player.get("name") or "Player"
            line.addWidget(face(name, player.get("steamId")))
            line.addWidget(OneLine(name, "row-title"), 1)
            self.rows.addLayout(line)
            if self.manages is not True:
                continue
            kick = button("Kick", lambda checked=False, p=player: self.act(p, AdminAction.KICK), "ghost")
            kick.setAccessibleName(f"Kick {name}")
            ban = button("Ban", lambda checked=False, p=player: self.act(p, AdminAction.BAN), "ghost")
            ban.setAccessibleName(f"Ban {name}")
            line.addWidget(kick)
            line.addWidget(ban)

    def act(self, player, action):
        name, key = player.get("name") or "this player", self.key()
        if self.may_manage() is not True:
            return
        if action is AdminAction.KICK:
            title, text, word = f"Kick {name}?", "They leave the world now and can join again.", "Kick"
        else:
            title, text, word = f"Ban {name}?", "They leave the world now and can’t join it again.", "Ban"
        if not confirm(self.window(), title, text, word, destructive=action is AdminAction.BAN):
            return

        def done(_, problem):
            if action is AdminAction.BAN and key and problem in ("", None, UNANSWERED):
                from .world_page import player_history
                player_history().banned(key, player["steamId"], player.get("name"))   # for the Banned list's names
            if problem == UNANSWERED:
                self.ctx.toast(NO_ANSWER, problem, "warning")
                self.load()
                return
            if problem:
                self.ctx.toast(f"Couldn’t {word.lower()} {name}", problem, "error")
                return
            self.ctx.toast(f"{name} was {'kicked' if action is AdminAction.KICK else 'banned'}", "", "success")
            self.load()

        self.run(AdminCommand(action, player["steamId"]), done)

    sending = False   # a message is on its way: Send and Enter wait for it (two clicks sent it twice)

    def broadcast(self):
        text = " ".join(self.message.text().split())
        if not text or self.sending or self.may_manage() is not True:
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
            if problem == UNANSWERED:   # the text stays: the player looks in the game before sending it again
                self.ctx.toast(NO_ANSWER, problem, "warning")
            elif problem:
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
from .state import (FRIENDS_CAN_JOIN, JOIN_TIP, ago, join_elapsed_text, live_line, map_name, replica_text, running_transfers_text,
                    size_text, start_eta_text)
from .way_in import WayIn, presses


def total_memory():
    """This PC's memory in bytes, or None (the Live tab's memory meter)."""
    try:
        import psutil
        return psutil.virtual_memory().total
    except Exception:   # noqa: BLE001 - psutil missing or refused: the meter says it isn't measured
        return None

TIMED_JOIN = (JoinStage.IN_GAME, JoinStage.STEAM_STARTING, JoinStage.STILL_LOADING, JoinStage.CHECKING)
OVER = (JoinStage.JOINED, JoinStage.CONNECTED, JoinStage.CANCELLED)   # nothing left to do for this join
TRAFFIC = {"on": "On", "waiting_for_host": "Waiting for the host", "error": "Error"}

LISTENING_TIP = ("These addresses answered from this PC. A friend’s router or firewall may still block them.")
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
PREP_WHY = ("About 36 GB, only the first time. You can use your PC meanwhile.")


# The same steps as pictures (step_track)
PREP_PLACES = (("Look", "search"), ("Download", "update"), ("Install", "pkg"), ("Check", "shield"), ("Ready", "okc"))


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
        from .start_steps import EDGES, told
        from .step_track import Amount, Ring, StepTrack
        frame, layout = card(spacing=16, margins=EDGES)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        self.ring = Ring("Download")
        self.title = label("Get this PC ready to host", "section", wrap=True)
        self.text = label("", "muted", wrap=True)
        from ..components import hint
        self.why = hint(f"{PREP_WHY_TITLE}\n\n{PREP_WHY}")
        self.why.setText("i")
        self.why.setAccessibleName(PREP_WHY_TITLE)
        layout.addLayout(told(self.ring, self.title, self.text, end=(self.why,)))
        self.track = StepTrack(PREP_PLACES)
        self.track.setAccessibleDescription("Server file download progress")
        layout.addWidget(self.track)
        self.bar = Amount(self.ring, self.track)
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
        ready = prep.ready
        unchecked = not busy and not ready and prep.installed   # all here, but a check of them didn't finish
        self.title.setText((progress.stage if progress else "Downloading server files") if busy else
                           "Server files are ready" if ready else
                           "Check the server files" if unchecked else "Get this PC ready to host")
        self.start.setText("Check server files" if unchecked else "Download server files")
        left = prep.left_text() if hasattr(prep, "left_text") else ""
        self.why.setVisible(busy)
        step = prep_step(progress.stage) if progress is not None else None
        measured = bool(progress and progress.total)
        self.bar.set(*((progress.done, progress.total) if measured else ()))
        self.track.setVisible(busy)
        self.track.show_at(step[0] - 1 if step else 0, "warning", "In progress")
        self.ring.say(*((PREP_PLACES[step[0] - 1 if step else 0][1], "warning", self.bar.share) if busy else
                        ("Alert", "error") if prep.failed else ("okc", "success") if ready else ("Download", "neutral")))
        amount = ""
        if measured:   # the ring says the part and the track the step: the line has what they can't show
            unit = GIB if progress.total >= GIB else 1024**2
            name = "GB" if unit == GIB else "MB"
            transfer = prep.transfer_text()
            amount = f"{(progress.done or 0) / unit:.1f} of {progress.total / unit:.1f} {name}" \
                + (f" · {transfer}" if transfer else "")
        self.text.setText(prep.inventory_text() if not busy else amount or prep_line(progress, left))
        self.text.setVisible(bool(self.text.text()))
        self.result.setText(prep.result if prep.failed else "")
        self.result.setVisible(bool(self.result.text()))
        self.start.setVisible(not busy and not ready)
        self.start.setEnabled(prep.can_prepare)
        self.cancel.setVisible(busy)
        self.cancel.setEnabled(prep.can_cancel)
        self.scan.setVisible(not busy)
        self.locate.setVisible(not busy and prep.client_found() is False)


class HostingView(QWidget):
    failed_above = False   # ...and so does the card that says why a start didn't finish
    bar_above = False   # the world's page shows the start's own steps above this tab (world_page.show_start)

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
        self.back = button("Worlds", lambda: go_up(ctx, WORLDS), "link", "Back")
        self.back.setAccessibleName("Back to Worlds")
        above = layout
        if embedded:   # the page's own header says all this: these take no room on the tab
            self.aside = QWidget(self)
            self.aside.hide()
            above = QVBoxLayout(self.aside)
        above.addWidget(self.back, 0, Qt.AlignmentFlag.AlignLeft)
        above.addSpacing(4)
        self.heading, self.subtitle, actions = header(above, "Hosting", " ", eyebrow="This PC")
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
        self.again = button("Start again", self.start_again, "secondary", "Play")
        self.again.setToolTip("Start the same world again, from its last save")
        problem_actions.addWidget(self.again)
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

        # What goes on now (0.5.6): only while something does; a world that just runs is the tiles below
        self.state_card, state_layout = card(spacing=10, margins=(24, 18, 24, 18))
        self.message = label("", "row-title", wrap=True)
        state_layout.addWidget(self.message)
        self.activity = Activity("Server step in progress")
        state_layout.addWidget(self.activity)
        self.eta = label("", "small")
        self.eta.setAccessibleName("Start time")
        state_layout.addWidget(self.eta)
        self.web_bar = QProgressBar()
        self.web_bar.setTextVisible(False)
        self.web_bar.setAccessibleName("Sharever web request progress")
        state_layout.addWidget(self.web_bar)
        self.join_text = label("", "row-title", wrap=True)
        state_layout.addWidget(self.join_text)
        self.way = WayIn()   # a join of the world that runs here: what to press in ARK, in order
        state_layout.addWidget(self.way)
        self.join_elapsed = label("", "small")
        state_layout.addWidget(self.join_elapsed)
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

        # How it goes, at a glance --------------------------------------------------------------
        self.glance = Glance(self.opens("people", "See who can play, and who played before"),
                             self.opens("saves", "See this world’s saves"),
                             (self.open_free_memory, "See which open programs use the most memory, and close the ones "
                                                     "you pick") if FreeMemory.supported() else (None, ""))
        page_layout, layout = layout, QVBoxLayout()   # the running world's own cards, evenly apart
        layout.setSpacing(16)
        page_layout.addLayout(layout)
        layout.addWidget(self.glance)
        self.limits = {}   # (world, started) -> how many can play
        self.roster = PlayersCard(ctx)
        layout.addWidget(self.roster)

        # What can be done in the world --------------------------------------------------------
        from .wild_respawn import RespawnCard
        self.commands = ServerCommands(ctx, self)
        self.respawn = RespawnCard(ctx)
        self.respawn.take(self.commands.wipe, self.commands.places[Kind.WIPE])
        self.controls = QGridLayout()
        self.controls.setSpacing(16)
        self.beside = None
        self.arrange()
        layout.addLayout(self.controls)

        # Needed rarely ------------------------------------------------------------------------
        self.crew = CrewCard(ctx)
        layout.addWidget(self.crew)
        layout.addWidget(self.commands.typed)
        body = QWidget()
        self.details = QGridLayout(body)
        self.details.setHorizontalSpacing(24)
        self.details.setVerticalSpacing(12)
        self.detail_values = {}
        for index, name in enumerate(("Running for", "Processor", "Server name in ARK", "Game port", "Query port",
                                      "Listening on", "Network game sessions", "Network game traffic",
                                      "Crew copies", "Free space", "In Task Manager", "Server folder")):
            cell = QVBoxLayout()
            cell.setSpacing(3)
            caption = OneLine(name, "caption")
            cell.addWidget(caption)
            value = label("—", "mono", wrap=True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if name == "Listening on":
                caption.setToolTip(LISTENING_TIP)
                value.setToolTip(LISTENING_TIP)
            if name == "In Task Manager":
                value.setText(SERVER_PROCESS)
                value.setToolTip("Ending it in Task Manager stops the server without saving.")
            cell.addWidget(value)
            # the folder has a row of its own: its path can't break where there are no spaces
            whole = name == "Server folder"
            self.details.addLayout(cell, index // 3 + whole, 0 if whole else index % 3, 1, 3 if whole else 1)
            self.detail_values[name] = value
        self.copies = QWidget()
        copies_layout = QVBoxLayout(self.copies)
        copies_layout.setContentsMargins(0, 4, 0, 0)
        copies_layout.setSpacing(8)
        copies_layout.addWidget(label("Copies", "caption"))
        self.copy_list = TransferList(ctx)
        copies_layout.addWidget(self.copy_list)
        self.details.addWidget(self.copies, self.details.rowCount(), 0, 1, 3)
        for column in range(3):
            self.details.setColumnStretch(column, 1)
        body.setContentsMargins(0, 12, 0, 6)
        # ARK runs without a console window (0.4.8: "Show server console" found none); its own log
        # shows what it is doing, live.
        self.console = button("Server log", self.open_log, "secondary", "Document")
        self.console.setToolTip("See what ARK is doing, as it writes it")
        self.technical = FoldCard("Info", "Technical details", rows=[body])
        self.details.addWidget(self.console, self.details.rowCount(), 0, 1, 3, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.technical)
        page_layout.addStretch()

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

    def opens(self, tab, hint):
        """(run, hint) of a tile that opens another tab of the world's page."""
        def run(_tile):
            page = self.world_page()
            if page is not None and tab in page.tabs_shown():
                page.show_tab(tab)
        return run, hint

    def world_page(self):
        page = self.parentWidget()
        while page is not None and not hasattr(page, "tabs_shown"):
            page = page.parentWidget()
        return page

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "beside"):
            self.arrange()

    def arrange(self):
        """Wild creatures and Time of day beside each other where both fit, else one under the other."""
        both = not self.commands.time.isHidden() and (self.respawn.isVisibleTo(self) or self.commands.offers)
        beside = both and self.width() >= PAIR
        if beside == self.beside:
            return
        self.beside = beside
        parts = (self.respawn, self.commands.time)
        for widget in parts:
            self.controls.removeWidget(widget)
        for index, widget in enumerate(parts):
            self.controls.addWidget(widget, 0 if beside else index, index if beside else 0, 1, 1 if beside else 2)
        for column in range(2):
            self.controls.setColumnStretch(column, 1)
            self.controls.setColumnMinimumWidth(column, 0)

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
        self.eta.setText(start_eta_text(view.evidence) if self.word == "Starting" and not self.bar_above else "")
        self.eta.setVisible(bool(self.eta.text()))
        own = getattr(hosting.join_target, "remote", False) is not True
        self.join_elapsed.setText(join_elapsed_text(hosting) if own and hosting.join_stage in TIMED_JOIN else "")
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
                   "Connect saves it first. Everyone playing will be disconnected.",
                   "Save and stop", picture=world_picture(self.ctx.view.world_map())):
            self.act(lambda: save_and_stop(self.ctx))

    def stop_starting(self):
        title = self.ctx.view.world_title() or "this world"
        if confirm(self.window(), f"Cancel starting {title}?", STOP_STARTING, "Cancel start", destructive=True,
                   cancel="Keep starting", picture=world_picture(self.ctx.view.world_map())):
            if self.ctx.notifier is not None:
                self.ctx.notifier.expect_stop()
            self.act(self.ctx.hosting.stop_starting)

    def open_log(self):
        ServerLogDialog(self.window(), self.ctx.hosting).exec()

    def open_free_memory(self, _tile=None):
        from .free_memory import open_free_memory, server_folders
        open_free_memory(self.window(), server_folders(self.ctx))

    def end_world(self):
        if confirm(self.window(), "End the server without saving?",
                   "Progress since the last save may be lost. Try Save and stop first if the server responds.",
                   "End server", destructive=True):
            if self.ctx.notifier is not None:
                self.ctx.notifier.expect_stop()
            self.act(self.ctx.hosting.emergency_stop)

    def limit(self, evidence):
        """How many can play in the world that runs here, asked once in each run (it reads the world's files)."""
        run = (evidence.world, evidence.started_at)
        if run not in self.limits:
            self.limits = {run: 0}
            views = getattr(getattr(self.ctx, "window", None), "views", None)
            world = self.ctx.view.world() or getattr(getattr(self.ctx.hosting, "engine", None), "worlds",
                                                     {}).get(evidence.world)
            if world is not None and views and hasattr(views[WORLDS], "truth"):
                words = views[WORLDS].truth(world).players_text
                self.limits[run] = int(words) if words.isdigit() else 0
        return self.limits[run]

    word = tone = ""   # what the last refresh said the server is doing (the page's header says the same)

    def live_words(self, word):
        """What a world that is up still waits for before friends can join: sharever.app has to see it, or the player
        appears offline. None: the world isn't up yet, or something is wrong; "" when all is well."""
        evidence = self.ctx.view.evidence
        if word != "Hosting" or evidence.message or not evidence.query_verified:
            return None
        line = live_line(self.ctx)
        return "" if line == FRIENDS_CAN_JOIN else line

    def saved_words(self):
        """When the world running here was last saved. ``saved_at`` is about this run only: a world with older saves
        isn't "No save yet"."""
        evidence = self.ctx.view.evidence
        if evidence.saved_at:
            return f"Saved {ago(evidence.saved_at).lower()}"
        world = self.ctx.view.world() or getattr(self.ctx.hosting.engine, "worlds", {}).get(evidence.world)
        return "Not saved yet" if getattr(world, "has_verified_save", False) is True else "No save yet"

    def ended_card(self):
        """The Worlds card of the world whose server just ended here, or None: starting it again can help."""
        evidence = self.ctx.view.evidence
        ended = getattr(evidence, "ended_world", None)
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        if not ended or evidence.process_running or not views or not hasattr(views[WORLDS], "card_that_starts"):
            return None
        return views[WORLDS].card_that_starts(ended)

    def ended_title(self):
        """The name of the world whose server just ended here, or ""."""
        ended = getattr(self.ctx.view.evidence, "ended_world", None)
        kept = next((w for w in self.ctx.hosting.worlds or () if w.key == ended), None) if ended else None
        named = getattr(self.ctx.hosting, "world_named", None)
        if kept is None and ended and callable(named):
            kept = named(ended)
        return getattr(kept, "title", "")

    def start_again(self):
        card = self.ended_card()
        if card is not None:
            card.action.click()

    def set_failed_above(self, shown):
        if shown != self.failed_above:
            self.failed_above = shown
            self.refresh()

    def set_bar_above(self, shown):
        if shown != self.bar_above:
            self.bar_above = shown
            self.refresh()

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
        word, tone, _step = view.status()
        running = view.running
        if running and word == "Needs attention" and current_step(ctx) is not None:
            word, tone = "Starting", "warning"   # its start still goes on: the words of its card and steps
        self.word, self.tone = word, tone
        busy = hosting.busy
        prep = ctx.preparation
        preparing = prep is not None and prep.busy
        ready = prep is None or prep.ready

        failed = word == "Needs attention" and not (running or busy)
        title = view.world_title() if running or (busy or failed) and evidence.world else (
            self.ended_title() if failed else "")
        self.heading.setText(title or "Hosting")
        self.heading.eyebrow.setText(("LIVE ON THIS PC" if word == "Hosting" else word.upper()) if running or busy
                                     or failed else "THIS PC")
        if running:
            # One sentence, as on the world's row (redesign phase 4): "The Island · Running on this PC ·
            # 3 players · saved 4 min ago".
            sentence = view.sentence() if hasattr(view, "sentence") else "Hosted on this PC"
            self.subtitle.setText(f"{map_name(view.world_map())} · {saved_together(sentence)}")
        elif preparing:
            self.subtitle.setText("Downloading the ARK server files to this PC (about 36 GB, usually 10–15 minutes)."
                                  if prep.doing() == "Downloading" else
                                  f"{prep.doing()} the ARK server files on this PC.")
        elif not ready:
            self.subtitle.setText("Download the ARK server files once (about 36 GB), then host worlds for your "
                                  "friends.")
        elif failed:   # what happened is right below
            self.subtitle.setText("It isn’t running on this PC now." if title else "No world is running on this PC now.")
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

        # The server is gone and this only says how it ended: once, in the bar or (a start that failed) in its card
        # above, never again below, and with no code of ours that nobody can use (24 Dec walk).
        over = not running and evidence.phase is Phase.CRASHED
        problem = self.error or ("" if over and self.failed_above else
                                 evidence.message if word == "Needs attention" else "")
        self.problem_box.set_problem(problem, self.problem_code() if self.error else None)
        reveal(self.problem_box, bool(problem))   # folds in and out: the cards below slide, never jump
        self.emergency.setVisible(running and word == "Needs attention" and not loading)
        self.dismiss.setVisible(not running and not busy and evidence.phase is Phase.CRASHED and word != "Stopped"
                                and hasattr(hosting, "dismiss_note"))
        self.emergency.setEnabled(not busy)
        self.again.setVisible(over and not busy and bool(problem) and self.ended_card() is not None)

        active = running or busy or preparing or word in ("Starting", "Saving", "Stopping")
        waits = self.live_words(word)
        said = view.message() if waits is None and not preparing else waits   # getting ready has its own card
        told = self.bar_above and word in ("Starting", "Preparing") and not problem   # the steps above say it
        self.message.setText("" if not said or said == problem or told else said)
        web = hosting.web_progress
        notice = (web.stage + (f" · {web.detail}" if web.detail else "")) if web else hosting.web_notice
        if notice == NEEDS_REVIEW and word in ("Starting", "Preparing"):
            # The start is still under way here: its own steps are the truth. The note comes back only if it
            # ends without the world up (it is cleared once the world answers).
            notice = ""
        if notice and notice != self.message.text() and not told:
            self.message.setText(notice)
        self.message.setVisible(bool(self.message.text()))
        # One bar at a time (23 Dec): a known amount on its own bar, anything else as the moving line, and neither
        # while the start card above shows its bar.
        measured = web is not None and bool(web.total)
        self.web_bar.setVisible(measured and not self.bar_above)
        if measured:
            self.web_bar.setRange(0, 1000)
            self.web_bar.setValue(max(0, min(1000, 1000 * (web.done or 0) // web.total)))
        # A join of the world that runs here. A friend's world has its own card, and once the player is in, the tile
        # above says so.
        target = hosting.join_target
        own = target is None or getattr(target, "remote", False) is not True
        stage = hosting.join_stage if own and hosting.join_stage not in OVER else None
        words = presses(stage, target) if stage is not None else ()
        joining = hosting.joining and own
        self.join_text.setText("" if stage is None or words else
                               stage.text(target) if target is not None else stage.message)
        self.join_text.setVisible(bool(self.join_text.text()))
        if words:
            self.way.show_stage(stage, target)
        self.way.setVisible(bool(words))
        self.cancel_join.setVisible(joining)
        self.activity.setVisible(not measured and not self.bar_above and not words and not preparing and (
            web is not None or word in ("Starting", "Saving", "Stopping") or joining))
        self.timed = word == "Starting" or joining or stage in TIMED_JOIN
        self.update_elapsed()
        self.sync_tick()

        reveal(self.idle, not active and ready and word in ("Stopped",))
        if self.prepare:
            reveal(self.prepare, preparing or not ready)

        up = running and word != "Starting"
        set_shown(self.glance, up)
        self.roster.set_running(up and hasattr(hosting, "admin"), evidence.players)
        self.commands.refresh()
        self.respawn.offer(self.commands.offers)
        self.console.setVisible(hasattr(hosting, "server_log"))
        if up:
            self.glance.show_players(evidence.players, self.limit(evidence))
            self.glance.show_saved(self.saved_words())
            self.glance.show_pc(evidence.server_memory_bytes, total_memory())

        self.respawn.refresh(evidence)
        self.arrange()
        self.firewall_row.refresh()
        self.visit.refresh()
        self.crew.refresh()
        self.handoff.refresh()
        # World copies: the handoff card lists them while a handover is on; otherwise Technical details does.
        handing_off = ctx.handoff is not None and ctx.handoff.active()
        copies = [] if handing_off else self.copy_list.refresh()
        self.copy_list.setVisible(bool(copies))
        self.copies.setVisible(bool(copies))
        moving = [] if handing_off or ctx.transfers is None else ctx.transfers.moving()
        self.copying.setText(running_transfers_text(moving))
        self.copying.setVisible(bool(moving))
        going_on = (self.message, self.eta, self.web_bar, self.activity, self.join_text, self.way, self.cancel_join,
                    self.copying)
        reveal(self.state_card, any(not part.isHidden() for part in going_on) and (
            active or word == "Checking" or word == "Needs attention" and not over))

        target = evidence.join_target or hosting.join_target
        network = network_of(ctx)
        shared = network.host if network is not None else None
        reveal(self.technical, running or target is not None or bool(copies))
        cpu = evidence.server_cpu_percent if up else None
        values = {
            "Running for": spent(time.time() - evidence.started_at) if up and evidence.started_at else "—",
            "Processor": f"{cpu:.0f}%" if cpu is not None else "—",
            "Server name in ARK": target.session if target else "—",
            "Game port": f"{target.game_port} UDP" if target else (str(evidence.local_port) if evidence.local_port else "—"),
            "Query port": f"{target.query_port} UDP" if target else (str(evidence.local_query_port)
                                                                     if evidence.local_query_port else "—"),
            "Listening on": listening_text(getattr(evidence, "reachability", None)),
            "Server folder": str(prep.jobs.root) if prep is not None else "—",
            "Network game sessions": str(shared.active_game_sessions) if shared is not None else "—",
            "Network game traffic": TRAFFIC.get(shared.game_traffic, "—") if shared is not None else "—",
            "Free space": size_text(free) if (free := prep.free_bytes_shown() if prep is not None else None) is not None
                          else "—",
            "Crew copies": replica_text(*ctx.handoff.replica()) or "—" if ctx.handoff is not None else "—",
        }
        for name, value in values.items():
            self.detail_values[name].setText(value)


class ServerLogDialog(Dialog):
    """ARK's own log for the world running here, refreshed every two seconds, passwords hidden."""

    def __init__(self, parent, hosting):
        super().__init__(parent, "Server log", confirm="Close", cancel=None,
                         why="What ARK writes while it runs. Passwords are hidden.")
        self.setMinimumWidth(LARGE)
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
                "ARK writes its log when the server stops, so it’s empty until then.")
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
