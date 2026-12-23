"""Setup guide: a short walkthrough over the main window, and the Home card that resumes it.

Every step is derived from state Connect already knows (linked, ARK found, server files,
worlds, invites). Steps that are already true are skipped. Progress is kept in UiState.
"""

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPointF, QRectF, Qt, QTimer,
)
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
)

from ..theme import Select
from ..components import (
    MOTION,
    COLORS, Activity, CheckCircle, Meter, button, divider, icon, label, mark_pixmap, reduces_motion, repolish, reveal,
)
from .. import link_path
from ..device_session import ConnectionState
from .state import map_name
from ..painting import ends_painters

STEPS = ("welcome", "link", "ark", "files", "world", "invite")
CHECKLIST = {
    "link": "Sign in",
    "ark": "ARK found",
    "files": "Server files",
    "world": "First world",
    "invite": "Invite a friend",
}
ADVANCE_MS = 900


def invite_text(ctx):
    """A short message a player can paste into a chat to bring a friend into their world."""
    view = ctx.view
    hosting = ctx.hosting
    session = None
    title = None
    if view is not None:
        target = view.evidence.join_target
        session = target.session if target is not None else None
        title = view.world_title() if view.running else None
    if not title and hosting is not None and hosting.worlds:
        title = tuple(hosting.worlds)[0].title
    name = session or title or "my world"
    return (f"Come play ARK: Survival Evolved with me on Sharever! Get Sharever Connect at sharever.app, then "
            f"press Join on “{name}” in Worlds. Connect opens ARK and finds the world for you.")


class SetupProgress:
    """Which setup steps are done, from existing state only."""

    def __init__(self, ctx, ui):
        self.ctx = ctx
        self.ui = ui

    def done(self, key):
        ctx, ui = self.ctx, self.ui
        if key == "welcome":
            return ui.welcomed
        if key == "link":
            return ctx.device is None or ctx.device.connection.state is ConnectionState.CONNECTED
        prep = ctx.preparation
        if key == "ark":
            return prep is None or prep.client_found() is True
        if key == "files":
            return prep is None or prep.ready
        if key == "world":
            hosting = ctx.hosting
            return hosting is None or ui.hosted or bool(hosting.worlds) or hosting.evidence.process_running is True
        if key == "invite":
            return ui.invited
        raise KeyError(key)

    def checklist(self):
        return [(key, CHECKLIST[key], self.done(key)) for key in STEPS if key in CHECKLIST]

    def remaining(self):
        return sum(1 for _, _, done in self.checklist() if not done)

    def next_open(self, start=0):
        """The first step at or after ``start`` that isn't done, or None."""
        for index in range(max(0, start), len(STEPS)):
            if not self.done(STEPS[index]):
                return index
        return None


class Dots(QWidget):
    """Progress dots: done steps quiet, the current one a crimson bar."""

    def __init__(self, count):
        super().__init__()
        self.count = count
        self.current = 0
        self.done = set()
        self.setFixedSize(count * 14 + 12, 10)

    def set(self, current, done):
        self.current, self.done = current, set(done)
        self.setAccessibleName(f"Step {current + 1} of {self.count}")
        self.update()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        x = 0.0
        for index in range(self.count):
            if index == self.current:
                painter.setBrush(QColor(COLORS["accentHighlight"]))
                painter.drawRoundedRect(QRectF(x, 2, 18, 6), 3, 3)
                x += 24
                continue
            painter.setBrush(QColor(COLORS["secondary"] if index in self.done else COLORS["border"]))
            painter.drawEllipse(QRectF(x, 2, 6, 6))
            x += 12


ILLUSTRATIONS = {
    "welcome": (None, ("Users", "Worlds")),
    "link": ("Link", ("Home", "Check")),
    "ark": ("Folder", ("Play", "Storage")),
    "files": ("Download", ("Storage", "Check")),
    "world": ("Worlds", ("Play", "Hosting")),
    "invite": ("Users", ("Copy", "Play")),
}


class Illustration(QWidget):
    """A centred badge in Sharever's line style: dark radial disc, crimson ring, one big icon, two satellites."""

    def __init__(self):
        super().__init__()
        self.key = "welcome"
        self.setFixedSize(200, 112)

    def set_step(self, key):
        self.key = key
        self.update()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        main, satellites = ILLUSTRATIONS[self.key]
        center = QPointF(self.width() / 2, self.height() / 2)
        gradient = QRadialGradient(center, 52)
        gradient.setColorAt(0, QColor("#2A1518"))
        gradient.setColorAt(1, QColor(COLORS["surface"]))
        ring = QColor(COLORS["accent"])
        ring.setAlphaF(0.55)
        painter.setPen(QPen(ring, 1.4))
        painter.setBrush(gradient)
        painter.drawEllipse(center, 50, 50)
        faint = QColor(COLORS["border"])
        painter.setPen(QPen(faint, 1, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, 64, 40)
        image = mark_pixmap(42) if main is None else icon(main, "accentHighlight", 40).pixmap(40, 40)
        size = 42 if main is None else 40
        painter.drawPixmap(QPointF(center.x() - size / 2, center.y() - size / 2), image)
        for (dx, dy), name in zip(((-70, -18), (70, 18)), satellites):
            spot = QPointF(center.x() + dx, center.y() + dy)
            painter.setPen(QPen(QColor(COLORS["border"]), 1))
            painter.setBrush(QColor(COLORS["elevated"]))
            painter.drawEllipse(spot, 17, 17)
            painter.drawPixmap(QPointF(spot.x() - 9, spot.y() - 9), icon(name, "secondary", 18).pixmap(18, 18))


class SetupGuide(QWidget):
    """Full-window overlay with one setup step per screen."""

    def __init__(self, ctx, ui, parent, on_close=lambda: None):
        super().__init__(parent)
        self.ctx = ctx
        self.ui = ui
        self.progress = SetupProgress(ctx, ui)
        self.on_close = on_close
        self.index = 0
        self.replay = False   # the welcome tour again, from Help: shows every screen, does nothing for real
        self.was_done = None
        self.transition = None
        self.pulse = None
        self.pending = QTimer(self)
        self.pending.setSingleShot(True)
        self.pending.setInterval(ADVANCE_MS)
        self.pending.timeout.connect(self.auto_advance)
        self.setAccessibleName("Setup guide")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        parent.installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)
        self.panel = QFrame()
        self.panel.setObjectName("guide")
        self.panel.setFixedWidth(560)
        panel = QVBoxLayout(self.panel)
        panel.setContentsMargins(28, 20, 28, 24)
        panel.setSpacing(0)
        top = QHBoxLayout()
        self.back = button("Back", self.go_back, "ghost")
        self.back.setFixedWidth(72)
        top.addWidget(self.back)
        top.addStretch()
        self.dots = Dots(len(STEPS))
        top.addWidget(self.dots)
        top.addStretch()
        self.close_button = button("", self.close_guide, "ghost", "Close")
        self.close_button.setIcon(icon("Close", "secondary", 16))
        self.close_button.setToolTip("Close the setup guide. You can continue later from Home.")
        self.close_button.setAccessibleName("Close setup guide")
        top.addWidget(self.close_button)
        panel.addLayout(top)
        panel.addSpacing(8)

        self.page = QWidget()
        page = QVBoxLayout(self.page)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(10)
        self.art = Illustration()
        page.addWidget(self.art, 0, Qt.AlignmentFlag.AlignHCenter)
        heading = QHBoxLayout()
        heading.setSpacing(10)
        heading.addStretch()
        self.check = CheckCircle(22)
        heading.addWidget(self.check)
        self.title = label("", "guide-title")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading.addWidget(self.title)
        heading.addStretch()
        page.addLayout(heading)
        self.text = label("", "muted", wrap=True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        page.addWidget(self.text)
        # Plain show/hide instead of a stacked widget, so wrapped text gets its full height.
        self.inline = QWidget()
        self.inline_layout = QVBoxLayout(self.inline)
        self.inline_layout.setContentsMargins(0, 0, 0, 0)
        page.addWidget(self.inline)
        self.inline_pages = {}
        self._build_inline()
        page.addSpacing(6)
        self.primary = button("", self.primary_action, "primary")
        self.primary.setMinimumWidth(240)
        page.addWidget(self.primary, 0, Qt.AlignmentFlag.AlignHCenter)
        self.skip = button("Skip for now", self.skip_step, "link")
        page.addWidget(self.skip, 0, Qt.AlignmentFlag.AlignHCenter)
        panel.addWidget(self.page)
        middle = QHBoxLayout()
        middle.addStretch(1)
        middle.addWidget(self.panel)  # no alignment flag: the card then gets the height its wrapped text needs
        middle.addStretch(1)
        outer.addLayout(middle)
        outer.addStretch(1)

        for source in (ctx.hosting, ctx.preparation):
            if source is not None:
                source.changed.connect(self.refresh)
        if ctx.device is not None:
            ctx.device.changed.connect(lambda *_: self.refresh())
        self.hide()

    # Inline step content --------------------------------------------------------------------
    def _build_inline(self):
        def page(key):
            widget = QWidget()
            layout = QVBoxLayout(widget)
            layout.setContentsMargins(0, 4, 0, 4)
            layout.setSpacing(8)
            self.inline_pages[key] = widget
            self.inline_layout.addWidget(widget)
            return layout

        page("welcome")
        layout = page("link")
        self.code = label("", "code")
        self.code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code.setAccessibleName("Pairing code")
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.code)
        self.link_web = button("Open sharever.app to approve", lambda: self.ctx.open_web(link_path(self.ctx.device.connection.code)),
                               "link",
                               "External")
        layout.addWidget(self.link_web, 0, Qt.AlignmentFlag.AlignHCenter)

        layout = page("ark")
        self.ark_path = label("", "mono", wrap=True)
        self.ark_path.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.ark_path)
        self.rescan = button("Scan again", self._rescan, "link")
        layout.addWidget(self.rescan, 0, Qt.AlignmentFlag.AlignHCenter)

        layout = page("files")
        self.files_activity = Activity("Server file download in progress")
        layout.addWidget(self.files_activity)
        self.files_meter = Meter()
        layout.addWidget(self.files_meter)
        self.files_amount = label("", "small", wrap=True)
        self.files_amount.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.files_amount)

        layout = page("world")
        self.choices = Select()
        self.choices.setAccessibleName("World to start")
        self.choice_signature = None
        layout.addWidget(self.choices)

        layout = page("invite")
        box = QFrame()
        box.setObjectName("invite")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(12, 10, 12, 10)
        self.invite = label("", "body", wrap=True)
        self.invite.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box_layout.addWidget(self.invite)
        layout.addWidget(box)
        layout.addWidget(label("To play yourself, press Join world in Connect. It opens ARK on this PC the "
                               "same way.", "small", wrap=True))

    def _rescan(self):
        if self.ctx.preparation is not None:
            self.ctx.preparation.scan()

    # Opening and moving ---------------------------------------------------------------------
    @property
    def key(self):
        return STEPS[self.index]

    @property
    def animated(self):
        return not reduces_motion()

    def open_replay(self):
        """The whole first-run guide again from its first screen (build13, the owner: from Help, all of it). A
        walk-through: every screen in order, its button only moves on. Nothing links, downloads, starts, copies
        or remembers anything, and closing it leaves the guide's own progress as it was."""
        self.replay = True
        self.close_button.setToolTip("Close the tour")
        self.close_button.setAccessibleName("Close the welcome tour")
        self.index = 0
        self.was_done = None
        self.cover()
        self.show()
        self.raise_()
        self.show_step(animate=False)
        self.primary.setFocus(Qt.FocusReason.OtherFocusReason)

    def open(self, index=None):
        self.replay = False
        self.close_button.setToolTip("Close the setup guide. You can continue later from Home.")
        self.close_button.setAccessibleName("Close setup guide")
        if index is None:
            index = self.ui.guide_step
            first = self.progress.next_open(0)
            # Resume where the player left, but never on a step that is already done.
            if self.progress.done(STEPS[min(index, len(STEPS) - 1)]):
                index = self.progress.next_open(index) if self.progress.next_open(index) is not None else first
        self.index = max(0, min(len(STEPS) - 1, index if index is not None else len(STEPS) - 1))
        self.was_done = None
        self.cover()
        self.show()
        self.raise_()
        self.show_step(animate=False)
        self.primary.setFocus(Qt.FocusReason.OtherFocusReason)

    def cover(self):
        self.setGeometry(self.parentWidget().rect())

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.cover()
        return False

    def go_to(self, index, direction=1):
        self.pending.stop()
        self.index = index
        if not self.replay:
            self.ui.set(guide_step=index)
        self.show_step(animate=True, direction=direction)

    def go_next(self):
        if self.replay:   # every screen, in order
            if self.index + 1 >= len(STEPS):
                self.close_guide(finished=True)
            else:
                self.go_to(self.index + 1)
            return
        following = self.progress.next_open(self.index + 1)
        if following is None:
            self.finish()
        else:
            self.go_to(following)

    def go_back(self):
        if self.index > 0:
            self.go_to(self.index - 1, direction=-1)

    def skip_step(self):
        if self.key == "welcome":
            self.ui.set(welcomed=True)
        following = self.index + 1
        while following < len(STEPS) and self.progress.done(STEPS[following]):
            following += 1
        if following >= len(STEPS):
            self.finish()
        else:
            self.go_to(following)

    def finish(self):
        if self.replay:
            self.close_guide(finished=True)
            return
        self.ui.set(guide_closed=True, guide_step=0)
        self.close_guide(finished=True)

    def close_guide(self, finished=False):
        self.pending.stop()
        self._stop_pulse()
        if not finished and not self.replay:
            self.ui.set(guide_step=self.index)
        self.replay = False
        self.hide()
        self.on_close()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close_guide()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        event.accept()  # the backdrop swallows clicks so nothing behind it changes

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(6, 6, 8, 190))

    def show_step(self, animate, direction=1):
        self.was_done = self.progress.done(self.key)
        self.check.set_state(self.was_done)
        self.refresh()
        if animate and self.animated:
            self._slide(direction)
        else:
            self.transition = None

    def _slide(self, direction):
        if self.transition is not None:
            self.transition.stop()
        effect = QGraphicsOpacityEffect(self.page)
        effect.setOpacity(0.0)
        self.page.setGraphicsEffect(effect)
        end = self.page.pos()
        # One run on the display clock moves both (Qt's animations step at 60 Hz on any screen: build14 audit).
        from ..frame_clock import ClockAnimation
        run = ClockAnimation(self)
        run.setDuration(MOTION["step"])
        run.setStartValue(0.0)
        run.setEndValue(1.0)
        run.setEasingCurve(QEasingCurve.Type.OutCubic)
        start = end + QPoint(28 * direction, 0)

        def step(value, effect=effect, page=self.page):
            value = float(value)
            effect.setOpacity(value)
            page.move(round(start.x() + (end.x() - start.x()) * value), end.y())
        run.valueChanged.connect(step)
        run.finished.connect(lambda: self.page.setGraphicsEffect(None))
        self.transition = run
        self.page.move(start)
        run.start()

    # Pulse while a background step runs -----------------------------------------------------
    def _set_waiting(self, waiting):
        if waiting and self.animated:
            if self.pulse is None:
                effect = QGraphicsOpacityEffect(self.primary)
                self.primary.setGraphicsEffect(effect)
                from ..frame_clock import ClockAnimation
                pulse = ClockAnimation(self)   # on the display clock; it loops by starting again
                pulse.holds_ui = False   # a loop while something waits: no 1 ms switch for it (frame_clock)
                pulse.setDuration(MOTION["pulse"])
                pulse.setKeyValueAt(0.0, 1.0)
                pulse.setKeyValueAt(0.5, 0.62)
                pulse.setKeyValueAt(1.0, 1.0)
                pulse.setEasingCurve(QEasingCurve.Type.InOutSine)
                pulse.valueChanged.connect(lambda value, e=effect: e.setOpacity(float(value)))
                # Loops only while the guide is on screen: a run left going would hold the clock (and its
                # garbage collection pause) for good after the window went away.
                pulse.finished.connect(lambda p=pulse: p.start() if self.pulse is p and self.isVisible() else None)
                self.pulse = pulse
                pulse.start()
        else:
            self._stop_pulse()

    def _stop_pulse(self):
        if self.pulse is not None:
            self.pulse.stop()
            self.pulse = None
            self.primary.setGraphicsEffect(None)

    # State ----------------------------------------------------------------------------------
    def refresh(self, *_):
        if not self.isVisible():
            return
        key = self.key
        done = self.progress.done(key)
        if self.was_done is False and done and key in ("link", "files", "world"):
            self.check.set_state(True, animate=True)
            if self.isVisible():
                self.pending.start()
        elif not done:
            self.check.set_state(False)
        self.was_done = done
        self.dots.set(self.index, [i for i, name in enumerate(STEPS) if self.progress.done(name)])
        self.back.setVisible(self.index > 0)
        self.art.set_step(key)
        for name, widget in self.inline_pages.items():
            widget.setVisible(name == key)
        self.check.setVisible(done and key != "welcome")
        getattr(self, f"_refresh_{key}")(done)
        if self.replay:
            # A walk-through: the screen as it is (done steps say so), its button only moves on, and nothing on
            # it acts: no code to approve, no scan, no map to pick, no skip.
            last = self.index == len(STEPS) - 1
            self._primary("Finish the tour" if last else "Next")
            for widget in (getattr(self, "code", None), getattr(self, "link_web", None), getattr(self, "rescan", None),
                           getattr(self, "choices", None)):
                if widget is not None:
                    widget.hide()   # each step's refresh sets these again when the real guide opens
            self.skip.hide()
            self._set_waiting(False)
            return
        waiting = self.primary.property("waiting") is True
        self.skip.setVisible(not done and key != "welcome")
        self._set_waiting(waiting)

    def _primary(self, text, enabled=True, waiting=False, tip=""):
        self.primary.setText(text)
        self.primary.setEnabled(enabled)
        self.primary.setToolTip(tip)
        self.primary.setProperty("waiting", waiting)

    def _refresh_welcome(self, done):
        self.title.setText("Welcome to Sharever Connect")
        self.text.setText("Play together. Host together. Run ARK worlds for your friends right from this PC. "
                          "No rented server, and your saves stay with you.")
        self._primary("Let’s go")

    def _refresh_link(self, done):
        device = self.ctx.device
        connection = device.connection if device is not None else None
        state = connection.state if connection is not None else ConnectionState.CONNECTED
        code = connection.code if connection is not None else None
        self.code.setText(code or "")
        self.code.setVisible(bool(code) and not done)
        self.link_web.setVisible(bool(code) and not done)
        if done:
            self.title.setText("This PC is linked")
            name = device.account_name if device is not None else None
            self.text.setText(f"Signed in as {name}." if name else "Worlds you start in Connect run here.")
            self._primary("Next")
        elif state is ConnectionState.WAITING or code:
            self.title.setText("Approve this PC")
            self.text.setText("Open sharever.app and enter this code. This step finishes by itself a few seconds "
                              "after you do.")
            self._primary("Waiting for approval…", enabled=False, waiting=True)
        elif state is ConnectionState.LOST:
            self.title.setText("Sign in")
            self.text.setText("Reconnecting to Sharever. This usually takes a few seconds.")
            self._primary("Reconnecting…", enabled=False, waiting=True)
        else:
            self.title.setText("Sign in")
            self.text.setText("Sign in to your Sharever account so the worlds you create there can run here.")
            self._primary("Sign in again" if state is ConnectionState.RECONNECT else "Sign in")

    def _refresh_ark(self, done):
        prep = self.ctx.preparation
        found = prep.client_found() if prep is not None else True
        install = None
        if prep is not None and prep.inventory is not None:
            install = next((item for item in prep.inventory.installations if item.kind == "client"), None)
        self.ark_path.setText(str(install.root) if install is not None else "")
        self.ark_path.setVisible(install is not None)
        self.rescan.setVisible(found is False)
        if done:
            self.title.setText("ARK is installed")
            self.text.setText("Found it! ARK: Survival Evolved is on this PC.")
            self._primary("Next")
        elif found is None:
            self.title.setText("Looking for ARK")
            self.text.setText("Checking Steam and your game folders.")
            self._primary("Checking…", enabled=False, waiting=True)
        else:
            self.title.setText("Find your game on this PC")
            self.text.setText("Couldn’t find ARK: Survival Evolved. Install it in Steam, or show Connect where "
                              "it’s installed.")
            self._primary("Locate ARK…")

    def _refresh_files(self, done):
        prep = self.ctx.preparation
        busy = prep is not None and prep.busy
        progress = prep.progress if busy else None
        measured = bool(progress and progress.total)
        self.files_activity.setVisible(busy and not measured)
        self.files_meter.setVisible(measured)
        if measured:
            self.files_meter.set_value((progress.done or 0) / progress.total)
            transfer = prep.transfer_text()
            self.files_amount.setText(f"{100 * (progress.done or 0) // progress.total}%"
                                      + (f" · {transfer}" if transfer else ""))
        else:
            self.files_amount.setText(progress.stage if progress else "")
        self.files_amount.setVisible(bool(self.files_amount.text()))
        if done:
            self.title.setText("Server files are ready")
            self.text.setText("This PC can host ARK worlds now.")
            self._primary("Next")
        elif busy:
            self.title.setText("Downloading server files")
            self.text.setText("The download runs in the background, so you can carry on and use your PC.")
            self._primary("Continue in background", waiting=True)
        else:
            self.title.setText("Download the server files")
            self.text.setText("Connect downloads the official ARK dedicated server from Steam. You only do "
                              "this once. It needs about 36 GB and usually takes 10–15 minutes.")
            can = prep is not None and prep.can_prepare
            self._primary("Download server files", enabled=can,
                          tip="" if can else "Connect can’t start the download yet. Press Get this PC ready on Home "
                                             "to see why.")

    def _world_choices(self):
        ctx = self.ctx
        hosting, prep = ctx.hosting, ctx.preparation
        choices = [(world.title, (world.key, None)) for world in (hosting.worlds if hosting is not None else ())]
        if hosting is not None and prep is not None and prep.ready:
            try:
                maps = hosting.engine.available_maps(prep.jobs.root)
            except Exception:
                maps = ()
            choices += [(f"New world · {map_name(key)}", (None, key)) for key in maps]
        return choices

    def _refresh_world(self, done):
        ctx = self.ctx
        hosting = ctx.hosting
        prep = ctx.preparation
        if done:
            self.choices.hide()
            self.title.setText("Your first world")
            word = ctx.view.status()[0] if ctx.view is not None else ""
            self.text.setText("It’s starting now. Large maps take a few minutes." if word == "Starting" else
                              "You have a world on this PC. Start it from Worlds any time.")
            self._primary("Next")
            return
        choices = self._world_choices()
        signature = tuple(choices)
        if signature != self.choice_signature:
            self.choice_signature = signature
            self.choices.clear()
            for text, data in choices:
                self.choices.addItem(text, data)
        self.choices.setVisible(bool(choices))
        self.title.setText("Start your first world")
        ready = prep is None or prep.ready
        starting = hosting is not None and hosting.busy
        if starting:
            self.text.setText("Starting your world. This can take a few minutes.")
            self._primary("Starting…", enabled=False, waiting=True)
        elif not ready:
            self.text.setText("Download the server files first. Then pick a map here.")
            self._primary("Start world", enabled=False, tip="Download the server files first.")
        else:
            self.text.setText("Pick a map for a new world. It runs on this PC and its saves stay here.")
            self._primary("Start world", enabled=bool(choices))

    def _refresh_invite(self, done):
        self.invite.setText(invite_text(self.ctx))
        self.title.setText("Invite your friends")
        self.text.setText("Your friends can join your world from Sharever Connect, and it opens ARK for "
                          "them. Send them this:")
        self._primary("Copy invite" if not done else "Finish")

    # Actions --------------------------------------------------------------------------------
    def primary_action(self):
        ctx, key = self.ctx, self.key
        if self.replay:
            self.go_next()
            return
        if key == "welcome":
            self.ui.set(welcomed=True)
            self.go_next()
        elif self.progress.done(key) and key != "invite":
            self.go_next()
        elif key == "link":
            signin = getattr(ctx.window, "request_signin", None)
            if not (callable(signin) and signin()):
                ctx.device.session.begin_pairing()
        elif key == "ark":
            ctx.preparation.choose_installation(self.window())
        elif key == "files":
            if ctx.preparation.busy:
                self.go_next()
            else:
                ctx.preparation.prepare(self.window())
        elif key == "world":
            data = self.choices.currentData()
            if not data:
                return
            key_, map_key = data
            world = next((item for item in ctx.hosting.worlds if item.key == key_), None)
            sharing = (world.allow_steam_family_sharing if world is not None
                       else ctx.preparation.jobs.allow_steam_family_sharing if ctx.preparation is not None else None)
            if ctx.hosting.start(key_, map_key, allow_steam_family_sharing=sharing):
                self.ui.set(hosted=True)
                self.refresh()
        elif key == "invite":
            if self.progress.done("invite") and self.primary.text() == "Finish":
                self.finish()
                return
            QApplication.clipboard().setText(invite_text(ctx))
            self.ui.set(invited=True)
            ctx.toast("Invite copied", "Paste it into your friends’ chat.", "success")
            self.check.set_state(True, animate=True)
            self.refresh()

    def auto_advance(self):
        if self.isVisible() and not self.replay and self.progress.done(self.key):
            self.go_next()


# Round 2: Home's "Get ready to play" lists four of the guide's steps; the first world isn't a chore to tick.
READY_STEPS = ("link", "ark", "files", "invite")
ROW_HEIGHT = 36
READY_ACTIONS = {   # the current step's button: its words, its icon and what a screen reader says
    "link": ("Link", "Link", "Sign in"),
    "ark": ("Find", "Folder", "Find your game on this PC"),
    "files": ("Download", "Download", "Get the server files"),
    "invite": ("Invite", "Users", "Invite a friend"),
}
READY_WORDS = {"link": "Sign in", "ark": "Find your game on this PC", "files": "Get the server files", "invite": "Invite a friend"}


class SetupCard(QFrame):
    """Home's "Get ready to play" (round 2): a checklist of four steps with a progress bar and "N of 4 done".
    Invite a friend has its own Invite button. Once all four are done it goes for good."""

    def __init__(self, ctx, ui, open_guide):
        super().__init__()
        self.setObjectName("setup")
        self.ctx = ctx
        self.ui = ui
        self.progress = SetupProgress(ctx, ui)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        self.setObjectName("card")
        layout.setContentsMargins(26, 20, 26, 16)
        top = QHBoxLayout()
        self.title = label("Get ready to play", "card-title")
        top.addWidget(self.title)
        top.addStretch()
        self.count = label("", "small")
        top.addWidget(self.count)
        self.hide_button = button("Hide", self.dismiss, "link")
        self.hide_button.setToolTip("Hide this card. You can still open the setup guide from Settings.")
        top.addWidget(self.hide_button)
        layout.addLayout(top)
        self.meter = Meter(tone="accent")
        self.meter.setAccessibleName("Setup progress")
        layout.addWidget(self.meter)
        self.items = {}
        self.actions = {}
        self.arrows = {}
        self.rows = []
        rows = QVBoxLayout()
        rows.setSpacing(0)
        for key in READY_STEPS:
            line = QWidget()
            line.setFixedHeight(ROW_HEIGHT)   # 36 px rows, no lines between them (design review)
            item = QHBoxLayout(line)
            item.setContentsMargins(0, 0, 0, 0)
            item.setSpacing(12)
            self.rows.append(line)
            mark = CheckCircle(20, filled=True)
            name = label(READY_WORDS[key], "row-heading")
            item.addWidget(mark)
            item.addWidget(name, 0)
            # The current step wears an arrow after its name (21 Dec: instead of a "Next: …" line).
            arrow = QLabel()
            arrow.setPixmap(icon("Chevron", "accentHighlight", 14).pixmap(14, 14))
            arrow.setFixedSize(14, 14)
            arrow.setAccessibleName("Next step")
            arrow.hide()
            self.arrows[key] = arrow
            item.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
            item.addStretch(1)
            # The current step's own button sits on its row; the others have none (design review).
            text, glyph, spoken = READY_ACTIONS[key]
            action = button(text, lambda _=False, k=key: open_guide(STEPS.index(k)), "secondary", glyph)
            action.setAccessibleName(spoken)
            action.setProperty("scale", "small")   # 30 px in a 36 px row: nothing cut
            item.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)
            self.actions[key] = action
            if key == "invite":
                self.invite = action
            rows.addWidget(line)
            self.items[key] = (mark, name)
        layout.addLayout(rows)
        self.next_text = label("", "small", wrap=True)
        self.resume = button("Open the setup guide", open_guide, "link")
        layout.addLayout(_row(self.next_text, self.resume))
        self.hide()  # Home.refresh shows it once it sits in the page

    def dismiss(self):
        reveal(self, False)  # folds away instead of vanishing; before the save, whose refresh would snap it shut
        self.ui.set(setup_hidden=True)

    def checklist(self):
        return [(key, READY_WORDS[key], self.progress.done(key)) for key in READY_STEPS]

    def remaining(self):
        return sum(1 for *_, finished in self.checklist() if not finished)

    @property
    def wanted(self):
        return self.wanted_with(self.remaining())

    def wanted_with(self, left):
        return not self.ui.setup_hidden and not getattr(self.ui, "ready_done", False) and left > 0

    def refresh(self):
        """Checks every step once and keeps the count (self.left), so Home's refresh needn't ask the disk again:
        on a slow disk each check of the server files is a file lookup."""
        items = self.checklist()
        total = len(items)
        done = sum(1 for *_, finished in items if finished)
        self.left = total - done
        if done == total and not getattr(self.ui, "ready_done", False):
            try:
                self.ui.set(ready_done=True)   # all four done once: the card goes for good
            except ValueError:
                pass
        current = next((key for key, _, finished in items if not finished), None)
        self.count.setText(f"{done} of {total} done")
        self.setAccessibleName(f"Get ready to play, {done} of {total} done")
        self.meter.set_value(done / total if total else 1)
        for key, _, finished in items:
            mark, name = self.items[key]
            mark.set_state(finished, key == current, animate=self.isVisible())
            if name.property("current") != (key == current) or name.property("done") != finished:
                name.setProperty("current", key == current)
                name.setProperty("done", finished)   # done rows go quiet
                repolish(name)
            self.actions[key].setVisible(key == current)
        hints = {
            "link": "Next: sign in to your Sharever account.",
            "ark": "Next: show Connect where ARK is installed.",
            "files": "Next: download the ARK server files.",
            "invite": "Next: invite your friends to your world.",
        }
        self.next_text.setText(hints.get(current, ""))   # spoken only: the arrow shows it
        self.next_text.setAccessibleName(hints.get(current, ""))
        self.next_text.hide()
        for key, arrow in self.arrows.items():
            arrow.setVisible(key == current)
        reveal(self, self.wanted_with(self.left), animate=False)


def _row(text, action):
    layout = QHBoxLayout()
    layout.setSpacing(12)
    layout.addWidget(text, 1)
    layout.addWidget(action)
    return layout
