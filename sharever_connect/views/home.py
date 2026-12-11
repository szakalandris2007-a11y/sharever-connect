"""Home: what is running now, whether this PC is ready, and where everything else lives (sharever.app)."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from ..components import Activity, Collapsible, Meter, Pill, button, card, confirm, icon, label
from ..device_session import ConnectionState
from ..pages import header, page
from .common import HOSTING, WORLDS, LinkCard, StatusTile, save_and_stop, save_now
from .network import HandoffCard, VisitCard, network_of, visit_name
from .state import JOIN_TIP, live_line, ago, first_start_text, map_name, start_eta_text

try:
    import psutil
except ImportError:  # pragma: no cover - psutil is a declared dependency
    psutil = None


def total_memory():
    try:
        return psutil.virtual_memory().total if psutil else None
    except Exception:
        return None


class HomeView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setObjectName("page")
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        _, self.summary, actions = header(layout, "Home", " ")

        from .welcome import WelcomeCard
        self.welcome = WelcomeCard(ctx)
        layout.addWidget(self.welcome)
        from .holiday import HolidayCard
        self.holiday = HolidayCard(ctx)
        layout.addWidget(self.holiday)

        self.setup = None
        self.show_setup = None
        if ctx.ui is not None:
            from .guide import SetupCard
            self.setup = SetupCard(ctx, ctx.ui, lambda: ctx.window.open_guide())
            layout.addWidget(self.setup)
            # Hidden once, never lost: the card comes back from here while setup isn't finished.
            self.show_setup = button("Getting started", self.bring_back_setup, "ghost", "Sparkle")
            self.show_setup.setToolTip("Show the getting-started steps again")
            actions.addWidget(self.show_setup)
        self.link_card = LinkCard(ctx) if ctx.device is not None else None
        if self.link_card:
            layout.addWidget(self.link_card)

        self.hero = None
        self.visit = None
        if ctx.hosting is not None:
            self.hero = self._build_hero()
            layout.addWidget(self.hero)
            # Hosting and visiting can run at once: the friend's world sits right under your own.
            self.visit = VisitCard(ctx)
            layout.addWidget(self.visit)
            self.cards = layout
            self.handoff = HandoffCard(ctx, compact=True)
            layout.addWidget(self.handoff)

        # Connect is the channel; making and managing things happens on the website.
        self.web, web_layout = card(spacing=10, margins=(20, 18, 20, 18))
        web_top = QHBoxLayout()
        web_top.setSpacing(12)
        mark = label("", "body")
        mark.setPixmap(icon("External", "accent", 20).pixmap(20, 20))
        web_top.addWidget(mark)
        web_words = QVBoxLayout()
        web_words.setSpacing(3)
        web_words.addWidget(label("Manage everything on sharever.app", "row-title"))
        web_words.addWidget(label("Create worlds, change their settings, add friends, manage your crew and see "
                                  "your PCs on the website. Connect starts, hosts and joins your worlds, and any change you make there "
                                  "shows up here within seconds.", "small", wrap=True))
        web_top.addLayout(web_words, 1)
        open_web = button("Open sharever.app", lambda: ctx.open_web("/app"), "secondary", "External")
        web_top.addWidget(open_web)
        web_layout.addLayout(web_top)
        layout.addWidget(self.web)

        # This PC at a glance, folded: one line says it all, details on demand.
        tiles_body = QWidget()
        tiles = QGridLayout(tiles_body)
        tiles.setSpacing(12)
        self.account = StatusTile("Sharever account")
        self.game = StatusTile("ARK on this PC")
        self.files = StatusTile("Server files")
        for column, tile in enumerate((self.account, self.game, self.files)):
            tiles.addWidget(tile, 0, column)
            tiles.setColumnStretch(column, 1)
        self.this_pc = Collapsible("This PC", tiles_body)
        layout.addWidget(self.this_pc)
        layout.addStretch(1)   # spare height goes below the cards, never into them (a wide, tall window)

        for source in (ctx.hosting, ctx.preparation):
            if source is not None:
                source.changed.connect(self.refresh)
        if ctx.device is not None:
            ctx.device.changed.connect(lambda *_: self.refresh())
        self.clock = QTimer(self)
        self.clock.setInterval(30_000)
        self.clock.timeout.connect(self.refresh)
        self.clock.start()
        self.tick = QTimer(self)
        self.tick.setInterval(1000)
        self.tick.timeout.connect(self.update_eta)
        self.starting = False
        self.first_start = None  # (install folder, phase) -> caption, so the history file isn't read on every change
        self.shown_worlds = None
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.holiday.refresh()      # a new day may start or end a season
        self.sync_tick()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.sync_tick()

    def sync_tick(self):
        if self.starting and self.isVisible():
            if not self.tick.isActive():
                self.tick.start()
        else:
            self.tick.stop()

    def update_eta(self):
        if self.hero is None:
            return
        self.eta.setText(start_eta_text(self.ctx.view.evidence) if self.starting else "")
        self.eta.setVisible(bool(self.eta.text()))

    # Hero ------------------------------------------------------------------------------------
    def _build_hero(self):
        ctx = self.ctx
        frame, layout = card(kind="hero", spacing=0, margins=(24, 22, 24, 22))
        body = QHBoxLayout()
        body.setSpacing(28)
        layout.addLayout(body)

        left = QVBoxLayout()
        left.setSpacing(12)
        status = QHBoxLayout()
        status.setSpacing(8)
        self.pill = Pill("Stopped")
        status.addWidget(self.pill)
        self.where = label("on this PC", "caption")
        status.addWidget(self.where)
        status.addStretch()
        left.addLayout(status)
        self.world_title = label("", "hero", wrap=True)
        self.world_meta = label("", "muted", wrap=True)
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addWidget(self.world_title)
        words.addWidget(self.world_meta)
        self.eta = label("", "small")
        self.eta.setAccessibleName("Start time")
        words.addWidget(self.eta)
        self.hint = label("", "small", wrap=True)
        words.addWidget(self.hint)
        left.addLayout(words)
        self.activity = Activity("Server step in progress")
        left.addWidget(self.activity)
        stats = QHBoxLayout()
        stats.setSpacing(28)
        self.stat_values = {}
        for name in ("Players", "Last save"):
            column = QVBoxLayout()
            column.setSpacing(3)
            column.addWidget(label(name, "caption"))
            value = label("—", "value")
            column.addWidget(value)
            self.stat_values[name] = value
            stats.addLayout(column)
        stats.addStretch()
        self.stats_box = QWidget()
        self.stats_box.setLayout(stats)
        left.addWidget(self.stats_box)
        left.addStretch()
        body.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(10)
        self.primary = button("Join world", self.primary_action, "primary", "Play")
        self.primary.setMinimumWidth(220)
        right.addWidget(self.primary)
        pair = QHBoxLayout()
        pair.setSpacing(8)
        self.save = button("Save now", lambda: save_now(ctx), "secondary")
        self.save.setToolTip("Save the world without stopping it")
        self.stop = button("Stop…", self.stop_world, "secondary")
        self.stop.setToolTip("Save the world, then shut the server down safely")
        pair.addWidget(self.save)
        pair.addWidget(self.stop)
        right.addLayout(pair)
        right.addSpacing(6)
        self.meters = {}
        self.meter_box = QWidget()
        meter_layout = QVBoxLayout(self.meter_box)
        meter_layout.setContentsMargins(0, 0, 0, 0)
        meter_layout.setSpacing(6)
        for name in ("CPU", "Memory"):
            line = QHBoxLayout()
            line.addWidget(label(name, "caption"))
            line.addStretch()
            value = label("", "mono")
            line.addWidget(value)
            meter_layout.addLayout(line)
            meter = Meter()
            meter_layout.addWidget(meter)
            self.meters[name] = (value, meter)
        right.addWidget(self.meter_box)
        right.addStretch()
        body.addLayout(right)
        return frame

    def primary_action(self):
        ctx = self.ctx
        view = ctx.view
        if view.running and view.evidence.join_target is not None:
            ctx.hosting.request_join()
            ctx.open_view(HOSTING)
        elif view.running:
            ctx.open_view(HOSTING)
        elif ctx.preparation is not None and not ctx.preparation.ready:
            ctx.open_view(HOSTING)
        else:
            ctx.open_view(WORLDS)

    def stop_world(self):
        title = self.ctx.view.world_title() or "this world"
        if confirm(self.window(), f"Stop {title}?",
                   "Connect saves your world first, then shuts the server down. Everyone playing will be disconnected.",
                   "Save and stop"):
            save_and_stop(self.ctx)

    # Refresh ---------------------------------------------------------------------------------
    def refresh(self, *_):
        ctx = self.ctx
        device = ctx.device
        linked = device is None or device.connection.state is ConnectionState.CONNECTED
        crew = getattr(ctx, "crew_worlds", None)
        if crew is not None and self.isVisible():
            crew.refresh()   # throttled; keeps friends' worlds fresh for Worlds and Start here
        if self.setup is not None:
            self.setup.refresh()
            self.show_setup.setVisible(not self.setup.wanted and ctx.ui.setup_hidden
                                       and self.setup.progress.remaining() > 0)
        if self.link_card:
            # The setup card's first step covers linking, so the big pairing card only shows without it.
            self.link_card.setVisible(not linked and (self.setup is None or not self.setup.wanted))  # even while it folds away

        if device is not None:
            self.account.set(*device.summary())
        else:
            self.account.set("Not available", "Account linking is off in this build", "neutral")

        prep = ctx.preparation
        if prep is not None:
            found = prep.client_found()
            if found is None:
                self.game.set("Checking…", "Looking for ARK in your Steam libraries", "neutral")
            elif found:
                self.game.set("Installed", "ARK: Survival Evolved found in Steam", "success")
            else:
                self.game.set("Not found", "Install ARK in Steam, or show Connect where it is in Settings", "warning")
            if prep.busy:
                progress = prep.progress
                percent = ""
                detail = progress.stage if progress else "Preparing"
                measured = bool(progress and progress.total)
                if measured:
                    percent = f" · {100 * (progress.done or 0) // progress.total}%"
                    transfer = prep.transfer_text()
                    detail += f" · {transfer}" if transfer else ""
                self.files.set("Downloading" + percent, detail, "warning", moving=not measured)
            elif prep.ready:
                self.files.set("Ready to host", "ARK server checked and good to go", "success")
            else:
                self.files.set("Not downloaded", "Only needed to host worlds (about 36 GB)", "neutral")
        else:
            self.game.set("Not available", "", "neutral")
            self.files.set("Not available", "", "neutral")

        if not linked:
            summary = "Link this PC to get started."
        elif prep is None:
            summary = "Hosting status isn’t available in this build."
        else:
            summary = "This PC is ready."
        if self.hero is not None:
            summary = self.refresh_hero(linked) or summary
            summary = self.refresh_visit(summary)
        elif prep is not None and not prep.ready:
            summary = "Download server files to host worlds from this PC."
        self.summary.setText(summary)
        ready = [tile.dot.tone == "success" for tile in (self.account, self.game, self.files)]
        self.this_pc.header.setText("This PC · All set" if all(ready) else
                                    f"This PC · {sum(ready)} of 3 ready")

    def refresh_hero(self, linked):
        ctx = self.ctx
        view = ctx.view
        word, tone, _ = view.status()
        self.pill.set(word, tone)
        active = view.running or word in ("Starting", "Saving", "Stopping", "Preparing")
        self.starting = word == "Starting"
        self.update_eta()
        self.sync_tick()
        self.activity.setVisible(word in ("Starting", "Saving", "Stopping", "Preparing") or ctx.hosting.joining)
        self.hint.setVisible(False)
        self.primary.setToolTip("")
        busy = ctx.hosting.busy
        if view.running:
            evidence = view.evidence
            self.world_title.setText(view.world_title())
            self.world_meta.setText(f"ARK: Survival Evolved · {map_name(evidence.map)}")
            self.where.setVisible(True)
            self.stats_box.setVisible(True)
            self.stat_values["Players"].setText(view.players_text())
            self.stat_values["Last save"].setText(ago(evidence.saved_at))
            joinable = evidence.join_target is not None
            self.primary.setText("Join world" if joinable else "View server")
            self.primary.setToolTip(JOIN_TIP if joinable else "")
            self.primary.setEnabled(not ctx.hosting.joining)
            self.save.setVisible(True)
            self.stop.setVisible(True)
            controllable = view.can_control() and not busy
            self.save.setEnabled(controllable)
            self.stop.setEnabled(controllable)
            cpu_text, cpu = view.cpu_text()
            memory_text, memory = view.memory_text(total_memory())
            self.meters["CPU"][0].setText(cpu_text)
            self.meters["CPU"][1].set_value(cpu)
            self.meters["Memory"][0].setText(memory_text)
            self.meters["Memory"][1].set_value(memory)
            self.meter_box.setVisible(True)
            if word == "Hosting":
                return f"{view.world_title()} is live. {live_line(self.ctx)}"
            if word == "Needs attention":
                return f"{view.world_title()} needs attention. Open Hosting for details."
            return f"{view.world_title()} is {word.lower()}…"
        self.where.setVisible(active)
        self.stats_box.setVisible(False)
        self.save.setVisible(False)
        self.stop.setVisible(False)
        self.meter_box.setVisible(False)
        self.primary.setEnabled(not busy)
        prep = ctx.preparation
        if word == "Preparing":
            self.world_title.setText("Getting this PC ready")
            self.world_meta.setText("Downloading and checking the ARK server files. The first download usually "
                                    "takes 10–15 minutes.")
            self.primary.setText("View progress")
            return "Downloading the ARK server files (usually 10–15 minutes)."
        if word == "Starting" and busy:
            self.world_title.setText("Starting your world")
            self.world_meta.setText("Loading the map. This can take a few minutes.")
            self.primary.setText("View server")
            return "Starting a world…"
        if prep is not None and not prep.ready:
            self.world_title.setText("Host worlds from this PC")
            self.world_meta.setText("Download the ARK server files once, and friends can join worlds running on "
                                    "your PC. No rented server, no monthly bill.")
            self.primary.setText("Get this PC ready")
            return "Download server files to host worlds from this PC." if linked else None
        self.world_title.setText("No world running right now")
        self.world_meta.setText("Start one of your worlds and your friends can hop in.")
        self.hint.setText(self.first_start_hint())
        self.hint.setVisible(bool(self.hint.text()))
        self.primary.setText("Choose a world")
        return "This PC is ready to host." if linked else None

    def refresh_visit(self, summary):
        self.visit.refresh()
        self.handoff.refresh()
        network = network_of(self.ctx)
        if self.visit.isHidden():
            return summary
        name = visit_name(self.ctx, network.guest if network is not None else None)
        # The world you're in goes first; while you host, your own world stays on top.
        running = self.ctx.view.running
        hero, visit = self.cards.indexOf(self.hero), self.cards.indexOf(self.visit)
        if (visit > hero) == (not running):
            moved = self.hero if running else self.visit
            self.cards.removeWidget(moved)
            self.cards.insertWidget(min(hero, visit), moved)
        if running:
            return f"{summary} You’re also visiting {name}."
        return f"You’re visiting {name}."

    def first_start_hint(self):
        prep = self.ctx.preparation
        if prep is None:
            return ""
        key = (str(prep.jobs.root), self.ctx.view.evidence.phase)
        if self.first_start is None or self.first_start[0] != key:
            self.first_start = (key, first_start_text(self.ctx.hosting, prep.jobs.root))
        return self.first_start[1]

    def bring_back_setup(self):
        self.ctx.ui.set(setup_hidden=False)
        self.refresh()
