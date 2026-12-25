"""Setup guide: a short walkthrough over the main window, and the Home card that resumes it.

Every step is derived from state Connect already knows (linked, ARK found, server files,
worlds, invites). Steps that are already true are skipped. Progress is kept in UiState.
"""

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPointF, QRectF, Qt, QTimer,
)
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)

from ..theme import Select, blit
from ..components import (
    MOTION,
    COLORS, Activity, CheckCircle, Meter, button, hinted, icon, icon_pixmap, label, reduces_motion, repolish, reveal,
    set_shown,
)
from .. import link_path, map_art
from ..device_session import ConnectionState
from ..map_tiles import _Picture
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
    return (f"Come play ARK: Survival Evolved with me! Get Sharever Connect at sharever.app, then press Join on “{name}” "
            "in Worlds.")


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


# Each step's name on the rail, its icon and the map whose art stands over it while it has no drawing of its own.
PICTURES = {
    "welcome": ("Welcome", "Flag", "island"),
    "link": ("Sign in", "Link", "crystal-isles"),
    "ark": ("ARK", "controller", "ragnarok"),
    "files": ("Server files", "Download", "scorched-earth"),
    "world": ("World", "Worlds", "center"),
    "invite": ("Invite", "Users", "lost-island"),
}
WIDE, TALL, LOW = 720, 210, 76   # the panel's width; its picture's height, and in a very low window
RADIUS = 18
STEP_TALL = 122   # px a step's own words and controls take at most


class StepRail(QWidget):
    """Every step as a picture with its name: done ones ticked, the current one lit, the rest quiet."""

    DISC = 32

    def __init__(self):
        super().__init__()
        self.current = 0
        self.done = set()
        self.setFixedHeight(self.DISC + 24)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set(self, current, done):
        self.current, self.done = current, set(done)
        self.setAccessibleName(f"Step {current + 1} of {len(STEPS)}: {PICTURES[STEPS[current]][0]}")
        self.update()

    def centre(self, index):
        return QPointF(self.width() / len(STEPS) * (index + 0.5), self.DISC / 2)

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        half, each = self.DISC / 2, self.width() / len(STEPS)
        for index in range(1, len(STEPS)):
            start, end = self.centre(index - 1), self.centre(index)
            line = QColor(COLORS["accent"] if index <= self.current else COLORS["border"])
            line.setAlpha(150 if index <= self.current else 255)
            painter.setPen(QPen(line, 2))
            painter.drawLine(QPointF(start.x() + half + 8, start.y()), QPointF(end.x() - half - 8, end.y()))
        font = QFont(self.font())
        font.setPixelSize(12)
        for index, key in enumerate(STEPS):
            name, glyph, _ = PICTURES[key]
            spot, here, done = self.centre(index), index == self.current, index in self.done
            fill = QColor(COLORS["accent"] if here or done else COLORS["hover"])
            if done and not here:
                fill.setAlpha(56)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawEllipse(spot, half, half)
            tone = "text" if here else "accentHighlight" if done else "muted"
            image = icon_pixmap("Check" if done and not here else glyph, tone, 16)
            painter.drawPixmap(QRectF(spot.x() - 8, spot.y() - 8, 16, 16), image, QRectF(image.rect()))
            font.setWeight(QFont.Weight.DemiBold if here else QFont.Weight.Normal)
            painter.setFont(font)
            painter.setPen(QColor(COLORS["text" if here else "secondary" if done else "muted"]))
            painter.drawText(QRectF(spot.x() - each / 2, self.DISC + 6, each, 18), Qt.AlignmentFlag.AlignCenter, name)


class StepPicture(QWidget):
    """The panel's top: the step's picture, darker towards its foot, where the step's title stands."""

    def __init__(self):
        super().__init__()
        self.pictures = {}
        self.key = self.before = None
        self.blend = 1.0
        self.setFixedHeight(TALL)

    def set_picture(self, key):
        if key != self.key:
            self.before, self.key = self.key, key
            if key not in self.pictures:
                self.pictures[key] = _Picture(self, *key)
            self.update()

    def set_blend(self, value):
        """How far the step's picture has come over the one before it."""
        self.blend = value
        self.update()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        shape = QPainterPath()   # round at the top only: the panel goes on under it
        shape.addRoundedRect(rect.adjusted(0, 0, 0, RADIUS), RADIUS - 1, RADIUS - 1)
        painter.setClipPath(shape)
        if self.key is not None:
            self.pictures[self.key].draw(painter, rect)
        if self.blend < 1 and self.before is not None:   # the picture before it, on its way out
            image = self.pictures[self.before].get(self.width(), self.height())
            if image is not None:
                painter.setOpacity(1.0 - self.blend)
                blit(painter, image, 0, 0)
                painter.setOpacity(1.0)
        shade = QLinearGradient(0, 0, 0, rect.height())
        foot = QColor(COLORS["elevated"])
        for at, strength in ((0, 40), (0.35, 70), (0.72, 205), (1, 255)):
            foot.setAlpha(strength)
            shade.setColorAt(at, foot)
        painter.fillRect(rect, shade)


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
        self.panel.setFixedWidth(WIDE)
        panel = QVBoxLayout(self.panel)
        panel.setContentsMargins(1, 1, 1, 1)   # inside the border
        panel.setSpacing(0)
        self.art = StepPicture()
        over = QVBoxLayout(self.art)
        over.setContentsMargins(28, 12, 12, 10)
        self.close_button = button("", self.close_guide, "ghost", "Close")
        self.close_button.setIcon(icon("Close", "text", 16))
        self.close_button.setToolTip("Close the setup guide. You can continue later from Home.")
        self.close_button.setAccessibleName("Close setup guide")
        over.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignRight)
        over.addStretch(1)
        heading = QHBoxLayout()
        heading.setSpacing(10)
        self.check = CheckCircle(22)
        heading.addWidget(self.check)
        self.title = hinted("", "", "guide-title")
        heading.addWidget(self.title, 1)
        over.addLayout(heading)
        panel.addWidget(self.art)

        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(28, 0, 28, 22)
        body.setSpacing(0)
        self.page = QWidget()
        page = QVBoxLayout(self.page)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(12)
        self.text = label("", "muted", wrap=True)
        page.addWidget(self.text)
        # Plain show/hide instead of a stacked widget, so wrapped text gets its full height.
        self.inline = QWidget()
        self.inline_layout = QVBoxLayout(self.inline)
        self.inline_layout.setContentsMargins(0, 0, 0, 0)
        page.addWidget(self.inline)
        page.addStretch(1)
        self.inline_pages = {}
        self._build_inline()
        body.addWidget(self.page, 1)
        body.addSpacing(14)
        self.rail = StepRail()
        body.addWidget(self.rail)
        body.addSpacing(18)
        foot = QHBoxLayout()   # always on the same line: Back, then Skip and the step's own button
        foot.setSpacing(10)
        self.back = button("Back", self.go_back, "ghost")
        foot.addWidget(self.back)
        foot.addStretch(1)
        self.skip = button("Skip for now", self.skip_step, "ghost")
        foot.addWidget(self.skip)
        self.primary = button("", self.primary_action, "primary")
        self.primary.setMinimumWidth(180)
        foot.addWidget(self.primary)
        body.addLayout(foot)
        panel.addWidget(self.body)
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
        self.code.setAccessibleName("Pairing code")
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.code)
        self.link_web = button("Open sharever.app to approve", lambda: self.ctx.open_web(link_path(self.ctx.device.connection.code)),
                               "link",
                               "External")
        layout.addWidget(self.link_web, 0, Qt.AlignmentFlag.AlignLeft)

        layout = page("ark")
        self.ark_path = label("", "mono", wrap=True)
        layout.addWidget(self.ark_path)
        self.rescan = button("Scan again", self._rescan, "secondary", "Refresh")
        layout.addWidget(self.rescan, 0, Qt.AlignmentFlag.AlignLeft)

        layout = page("files")
        self.files_activity = Activity("Server file download in progress")
        layout.addWidget(self.files_activity)
        self.files_meter = Meter()
        layout.addWidget(self.files_meter)
        self.files_amount = label("", "small", wrap=True)
        layout.addWidget(self.files_amount)

        layout = page("world")
        self.choices = Select()
        self.choices.setAccessibleName("World to start")
        self.choice_signature = None
        self.picked = False   # a map was chosen here: its own picture shows instead of the step's
        self.choices.activated.connect(self.pick)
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
        self.fit()

    def fit(self):
        """The panel in the window it has: the same height on every step, so its buttons stay where they are; in a
        low window the picture gives way first, then the rail."""
        self.panel.setFixedWidth(max(320, min(WIDE, self.width() - 48)))
        room = self.height() - 48 - 2
        self.page.setMinimumHeight(0)
        set_shown(self.rail, room >= 400)
        rest = 14 + 18 + 22 + self.primary.sizeHint().height() + (self.rail.height() if room >= 400 else 0)
        tall = max(LOW, min(TALL, room - rest - STEP_TALL))
        self.art.setFixedHeight(tall)
        self.page.setMinimumHeight(max(0, min(STEP_TALL, room - rest - tall)))

    def pick(self, *_):
        self.picked = True
        self.show_picture()

    def show_picture(self):
        """The step's picture; choosing a map for a new world shows that map."""
        art = map_art.scene(f"guide-{self.key}", PICTURES[self.key][2])
        if self.key == "world" and self.picked:
            chosen = self.choices.currentData()
            if chosen and chosen[1]:
                art = "card", map_art.card_key(map_name(chosen[1]))
        self.art.set_picture(art)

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
            self.art.set_blend(1.0)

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
            self.art.set_blend(value)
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
        self.rail.set(self.index, [i for i, name in enumerate(STEPS) if self.progress.done(name)])
        self.back.setVisible(self.index > 0)
        self.show_picture()
        for name, widget in self.inline_pages.items():
            widget.setVisible(name == key)
        self.check.setVisible(done and key != "welcome")
        self.title.set_tip("")
        getattr(self, f"_refresh_{key}")(done)
        set_shown(self.text, bool(self.text.text()))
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
        self.text.setText("Run ARK worlds for your friends, right from this PC.")
        self.title.set_tip("No rented server, and your saves stay with you.")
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
            self.title.setText("This PC is signed in")
            name = device.account_name if device is not None else None
            self.text.setText(f"Signed in as {name}." if name else "")
            self._primary("Next")
        elif state is ConnectionState.WAITING or code:
            self.title.setText("Approve this PC")
            self.text.setText("Open sharever.app and enter this code.")
            self.title.set_tip("This step finishes by itself a few seconds after you enter the code.")
            self._primary("Waiting for approval…", enabled=False, waiting=True)
        elif state is ConnectionState.LOST:
            self.title.setText("Sign in")
            self.text.setText("This usually takes a few seconds.")
            self._primary("Reconnecting…", enabled=False, waiting=True)
        else:
            self.title.setText("Sign in")
            self.text.setText("Then your worlds can run on this PC.")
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
            self.text.setText("")
            self._primary("Next")
        elif found is None:
            self.title.setText("Looking for ARK")
            self.text.setText("Checking Steam and your game folders.")
            self._primary("Checking…", enabled=False, waiting=True)
        else:
            self.title.setText("Find your game on this PC")
            self.text.setText("Install ARK: Survival Evolved in Steam, or show Connect where it is.")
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
            self.text.setText("")
            self._primary("Next")
        elif busy:
            self.title.setText("Downloading server files")
            self.text.setText("It runs in the background, so you can carry on.")
            self._primary("Continue in background", waiting=True)
        elif prep is not None and prep.failed and prep.result:   # it stopped: say why here, not only in a notice
            self.title.setText("The download didn’t finish")
            self.text.setText(prep.result)
            self._primary("Try again", enabled=prep.can_prepare)
        else:
            self.title.setText("Download the server files")
            self.text.setText("About 36 GB, usually 10–15 minutes. You only do this once.")
            self.title.set_tip("It is the official ARK dedicated server, downloaded from Steam.")
            can = prep is not None and prep.can_prepare
            self._primary("Download server files", enabled=can,
                          tip="" if can else "Connect can’t start the download yet. Press Get this PC ready on Worlds "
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
                              "")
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
            busy = getattr(prep, "busy", False)
            self.text.setText("The server files are downloading. Then pick a map here." if busy else
                              "Download the server files first. Then pick a map here.")
            self._primary("Start world", enabled=False, tip="Wait for the server files first." if busy else
                          "Download the server files first.")
        else:
            self.text.setText("Pick a map. The world runs on this PC and its saves stay here.")
            self._primary("Start world", enabled=bool(choices))

    def _refresh_invite(self, done):
        self.invite.setText(invite_text(self.ctx))
        self.title.setText("Invite your friends")
        self.text.setText("Send them this:")
        self.title.set_tip("They join from Sharever Connect, and it opens ARK for them. To play yourself, press Join in "
                           "Connect.")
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
            from .start_guard import allow_start
            if not allow_start(ctx, self.window(), None, world.title if world is not None else "your world"):
                return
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
            # 36 px rows, no lines between them (design review); beside a taller What's coming they stand further apart
            line.setMinimumHeight(ROW_HEIGHT)
            line.setMaximumHeight(ROW_HEIGHT + 20)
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
        layout.addLayout(rows, 1)
        layout.addStretch()   # what the rows don't take goes under them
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
        prep = self.ctx.preparation
        failed = current == "files" and prep is not None and prep.failed and not prep.busy
        if failed:
            self.next_text.setText("The download didn’t finish. Press Download to see why.")
        self.next_text.setVisible(failed)
        self.actions["files"].setText("View progress" if prep is not None and prep.busy else READY_ACTIONS["files"][0])
        for key, arrow in self.arrows.items():
            arrow.setVisible(key == current)
        reveal(self, self.wanted_with(self.left), animate=False)


def _row(text, action):
    layout = QHBoxLayout()
    layout.setSpacing(12)
    layout.addWidget(text, 1)
    layout.addWidget(action)
    return layout
