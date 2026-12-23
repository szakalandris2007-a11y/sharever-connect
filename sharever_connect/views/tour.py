"""The Sharever tour (build13 plan): Sharever from A to Z, one short sentence a step, floating over the real
controls across pages. Opened once on the first launch, then from Home ("Take the Sharever tour") and Help.

It only shows things: it opens pages and lights up a control, but never presses anything. Esc, Skip tour or
the close button stop it where it is, and it carries on from there next time (UiState.tour_step).
"""

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QEasingCurve, QEvent, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from ..components import COLORS, button, icon, label, reduces_motion
from .common import FRIENDS, GAMES, HELP, HOME, SETTINGS, SUPPORT, WORLDS
from ..painting import ends_painters

TITLE = "Take the Sharever tour"
CARD_WIDTH = 380
GAP = 16          # between the lit control and the card
EDGE = 16         # the card keeps this far from the window's edges
HALO = 8          # the light reaches this far around the control
MOVE_MS = 300     # the light and the card glide to the next control


@dataclass(frozen=True)
class Step:
    key: str
    page: int | None     # the page to open first (None: stay where the tour is)
    title: str
    text: str


@dataclass(frozen=True)
class WalkStep(Step):
    """A step of one of Help's guides (21 Dec): the player does it, and the step checks itself off (``done``).
    ``press(window)``: what a click on the light does when the lit control isn't a button (a world's card).
    ``hold``: Next waits until the step is done (build18: no world yet, the guide stays on New world)."""
    done: Callable | None = None
    press: Callable | None = None
    hold: bool = False


STEPS = (   # wording reviewed with the owner's feedback (20 Dec): plain, one sentence, nothing it can't keep
    Step("welcome", HOME, "Welcome to Sharever",
         "Play ARK with your friends on your own PCs, with no rented server needed."),
    Step("how", HOME, "How it works",
         "One of you presses Start, and friends join through the Sharever network, with no port forwarding."),
    Step("server", HOME, "What's a dedicated server?",
         "ARK's own server program, which keeps your world open for everyone while it runs."),
    Step("private", HOME, "Between your PCs",
         "Your saves and game traffic travel encrypted between your PCs, and sharever.app never sees them."),
    Step("your-pc", HOME, "It runs on your PC",
         "A running world uses some memory and upload, and Connect can save and stop it when nobody plays."),
    Step("ready", HOME, "Get this PC ready",
         "Connect checks your sign-in, ARK and the server files here, and green means this PC can host."),
    Step("worlds", WORLDS, "Worlds",
         "Your worlds and the ones friends share with you: start, join and change them here."),
    Step("new-world", WORLDS, "New world",
         "Pick a map, how you want to play and any mods, and your world is ready to start."),
    Step("friends", FRIENDS, "Friends",
         "Add friends by their username, then invite them to your worlds or your crew."),
    Step("games", GAMES, "Games",
         "ARK: Survival Evolved on Steam works today, and the vote for the next game is one press away."),
    Step("help", HELP, "Help",
         "Search any question, or let Help walk you through a fix step by step."),
    Step("settings", SETTINGS, "Settings",
         "How Connect runs on this PC: startup, notifications, storage and server files."),
    Step("support", SUPPORT, "Support Sharever",
         "If you'd like to help keep Sharever running, this is where you can chip in."),
    Step("later", HOME, "What's coming",
         "See what's planned next for games, features and the community."),
    Step("done", HOME, "That's the tour!",
         "Have fun out there, and take the tour again any time from Home or Help."),
)


def target(window, key):
    """The control a step lights up, or None for a card in the middle of the window."""
    views = getattr(window, "views", ())
    nav = getattr(window, "nav", {})
    home = views[HOME] if len(views) > HOME else None
    if key in ("welcome", "private"):
        return getattr(home, "welcome", None)
    if key == "how":
        welcome = getattr(home, "welcome", None)
        return getattr(welcome, "start", None)
    if key == "ready":
        setup = getattr(home, "setup", None)
        if setup is not None and setup.isVisible():
            return setup
        return getattr(home, "connection", None)
    if key == "worlds":
        return nav.get(WORLDS)
    if key == "new-world":
        worlds = views[WORLDS] if len(views) > WORLDS else None
        return getattr(worlds, "new_world", None)
    if key == "games":
        return window.nav.get(GAMES)
    page = {"friends": FRIENDS, "help": HELP, "settings": SETTINGS, "support": SUPPORT}.get(key)
    if page is not None:
        return nav.get(page)
    if key == "later":
        return getattr(home, "roadmap", None)
    return None


class Tour(QWidget):
    """A full-window layer: the window dimmed except around one control, and a small card beside it."""

    def __init__(self, window, ui, parent):
        super().__init__(parent)
        self.window = window
        self.ui = ui
        self.index = 0
        self.steps, self.find, self.walk = STEPS, target, None   # a Help guide's walk replaces them while it runs
        self.light = QRectF()       # where the light is now, in this layer's coordinates (empty: none)
        self.away = False           # a guide's player is on another page (through the light): only the card shows
        self.setAccessibleName("Sharever tour")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        parent.installEventFilter(self)
        # On the display clock, like every motion in Connect: a QVariantAnimation steps on Qt's 16 ms timer,
        # 60 steps a second whatever the screen's refresh (build14 audit). Each step repaints only around the
        # light (_moved), so it is small motion: a step every refresh.
        from ..frame_clock import ClockAnimation
        self.glide = ClockAnimation(self)
        self.glide.setDuration(MOVE_MS)
        self.glide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.glide.setStartValue(0.0)
        self.glide.setEndValue(1.0)
        self._glide_from = self._glide_to = QRectF()
        self.glide.valueChanged.connect(self._glided)

        self.card = QFrame(self)
        self.card.setObjectName("guide")
        self.card.setFixedWidth(CARD_WIDTH)
        column = QVBoxLayout(self.card)
        column.setContentsMargins(22, 16, 22, 18)
        column.setSpacing(6)
        top = QHBoxLayout()
        self.count = label("", "eyebrow")
        top.addWidget(self.count, 1)
        self.close_button = button("", self.close_tour, "ghost", "Close")
        self.close_button.setIcon(icon("Close", "secondary", 14))
        self.close_button.setToolTip("Close the tour. It carries on from here next time.")
        self.close_button.setAccessibleName("Close the tour")
        top.addWidget(self.close_button)
        column.addLayout(top)
        self.title = label("", "card-title", wrap=True)
        column.addWidget(self.title)
        self.text = label("", "muted", wrap=True)
        column.addWidget(self.text)
        column.addSpacing(8)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.skip = button("Skip tour", self.close_tour, "link")
        buttons.addWidget(self.skip)
        buttons.addStretch(1)
        self.back = button("Back", self.go_back, "ghost")
        buttons.addWidget(self.back)
        self.next = button("Next", self.go_next, "primary")
        buttons.addWidget(self.next)
        column.addLayout(buttons)
        self.hide()

    # Opening and moving ---------------------------------------------------------------------
    @property
    def step(self):
        return self.steps[self.index]

    def open(self, start=None):
        """From ``start``, or where it was left (from the first step once it was finished)."""
        self.end_walk()
        if start is None:
            start = 0 if self.ui.tour_done else self.ui.tour_step
        self.index = max(0, min(len(STEPS) - 1, start))
        if not self.ui.tour_offered:
            self.ui.set(tour_offered=True)
        self._open()

    def open_walk(self, name, steps, find):
        """One of Help's guides, step by step over the real controls: it starts at the first step not done yet,
        the player does each step in the app (the lit control takes clicks), and a step done while it shows
        moves on. It never closes by itself: the last step waits for Done, and Close is always there
        (21 Dec, the owner). A guide already done shows again from its first step. It keeps no place: the tour's
        own progress is left as it was."""
        from PySide6.QtCore import QTimer
        self.steps, self.find, self.walk = tuple(steps), find, name
        self.index = next((i for i, s in enumerate(self.steps) if not (s.done and s.done())), 0)
        self.setAccessibleName(f"Guide: {name}")
        if getattr(self, "watch", None) is None:
            self.watch = QTimer(self)
            self.watch.setInterval(400)
            self.watch.timeout.connect(self._check_walk)
        self.watch.start()
        self._open()

    def end_walk(self):
        self.set_away(False)
        if self.walk is not None:
            self.steps, self.find, self.walk = STEPS, target, None
            self.setAccessibleName("Sharever tour")
            if getattr(self, "watch", None) is not None:
                self.watch.stop()

    def step_done(self):
        done = self.step.done
        return bool(done is not None and done())

    def _check_walk(self):
        """A step the player does while it shows checks itself off and the next one not done yet lights up; the
        last one says it's done and waits for Done. A step that was done before it showed stays until Next."""
        if self.walk is None or not self.isVisible():
            return
        now = self.step_done()
        was, self._was_done = getattr(self, "_was_done", False), now
        if now != was:
            if now and self.index + 1 < len(self.steps):
                after = next((i for i in range(self.index + 1, len(self.steps) - 1)
                              if not (self.steps[i].done and self.steps[i].done())), len(self.steps) - 1)
                self.go_to(after)
                return
            self._count()
        self.follow_page()

    def follow_page(self):
        """build18: a guide's player who went to another page through the lit control (New world) works there:
        the window is theirs and only the card stays, in a corner. Back on the step's page, the light is too."""
        step = self.step
        away = bool(self.walk is not None and step.page is not None and hasattr(self.window, "stack")
                    and self.window.stack.currentIndex() != step.page and not self.step_done())
        if away != self.away:
            self.set_away(away)
            self.glide.stop()
            self._moved(QRectF() if away else self.goal())

    def set_away(self, away):
        self.away = away
        if not away:
            self.clearMask()

    def _open(self):
        self.cover()
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.show_step(animate=False)

    def cover(self):
        self.setGeometry(self.parentWidget().rect())

    def go_to(self, index):
        self.index = index
        if self.walk is None:
            self.ui.set(tour_step=index)
        self.show_step(animate=True)

    def holding(self):
        """A guide's step that must be done before Next (``WalkStep.hold``)."""
        return bool(self.walk is not None and getattr(self.step, "hold", False) and not self.step_done())

    def go_next(self):
        if self.holding():
            return
        if self.index + 1 >= len(self.steps):
            self.finish()
        else:
            self.go_to(self.index + 1)

    def go_back(self):
        if self.index > 0:
            self.go_to(self.index - 1)

    def finish(self):
        if self.walk is None:
            self.ui.set(tour_done=True, tour_step=0)
        self.close_tour(finished=True)

    def close_tour(self, finished=False):
        self.glide.stop()
        if not finished and self.walk is None:
            self.ui.set(tour_step=self.index)
        walked = self.walk is not None
        self.end_walk()
        self.hide()
        page = self.window.stack.currentWidget() if hasattr(self.window, "stack") else None
        if page is not None:
            page.setFocus(Qt.FocusReason.OtherFocusReason)   # not the search field: no caret, no focus ring
        home = self.window.views[HOME] if getattr(self.window, "views", None) else None
        if home is not None and hasattr(home, "refresh"):
            home.refresh()
        helper = self.window.views[HELP] if walked and getattr(self.window, "views", None) else None
        if helper is not None and hasattr(helper, "refresh_guides"):
            helper.refresh_guides()

    # One step ---------------------------------------------------------------------------------
    def show_step(self, animate):
        step = self.step
        if step.page is not None and self.window.stack.currentIndex() != step.page:
            self.window.open_view(step.page)
            enter = getattr(self.window, "page_enter", None)
            if enter is not None:
                enter.tween.finish()
        self._was_done = self.step_done() if self.walk is not None else False
        self.set_away(False)
        self._count()
        self.title.setText(step.title)
        self.text.setText(step.text)
        last = self.index + 1 >= len(self.steps)
        if self.walk is not None:   # a guide: Done at the end, and Close on every step
            self.next.setText("Done" if last else "Next")
            self.skip.setText("Close")
            self.skip.setVisible(True)
            self.close_button.setToolTip("Close the guide")
            self.close_button.setAccessibleName("Close the guide")
        else:
            self.next.setText("Finish" if last else "Next")
            self.skip.setText("Skip tour")
            self.skip.setVisible(not last)
            self.close_button.setToolTip("Close the tour. It carries on from here next time.")
            self.close_button.setAccessibleName("Close the tour")
        self.back.setVisible(self.index > 0)
        self.card.adjustSize()
        goal = self.goal()
        if animate and not reduces_motion() and not self.light.isEmpty() and not goal.isEmpty():
            self.glide.stop()
            self._glide_from, self._glide_to = QRectF(self.light), QRectF(goal)
            self.glide.start()
        else:
            self._moved(goal)

    def _count(self):
        words = f"{self.index + 1} OF {len(self.steps)}"
        if self.walk is not None and self.step_done():
            words += " · DONE ✓"
        self.count.setText(words)
        self.next.setEnabled(not self.holding())
        self.card.adjustSize()

    def goal(self):
        """The lit control's rectangle with its halo, scrolled into view first; empty when there is none."""
        widget = self.find(self.window, self.step.key)
        if widget is None or not widget.isVisible():
            return QRectF()
        scroll = self.window.stack.currentWidget()
        if isinstance(scroll, QScrollArea) and scroll.widget() is not None and scroll.widget().isAncestorOf(widget):
            scroll.ensureWidgetVisible(widget, 0, 2 * HALO + GAP)
        corner = widget.mapTo(self.parentWidget(), widget.rect().topLeft())
        rect = QRectF(QRect(corner, widget.size())).adjusted(-HALO, -HALO, HALO, HALO)
        return rect.intersected(QRectF(self.rect()).adjusted(2, 2, -2, -2))

    def _glided(self, t):
        a, b = self._glide_from, self._glide_to
        t = float(t)
        self._moved(QRectF(a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t,
                           a.width() + (b.width() - a.width()) * t, a.height() + (b.height() - a.height()) * t))

    def _moved(self, rect):
        old, self.light = self.light, QRectF(rect)
        self.place_card()
        if old.isEmpty() or self.light.isEmpty():
            self.update()
        else:
            # Only where the light was and is: the dim around it doesn't change, and the whole layer over a 4K
            # window cost a frame of 8 ms per glide step (build14 audit: 80 steps a second at 240 Hz).
            self.update(old.united(self.light).adjusted(-3, -3, 3, 3).toAlignedRect())

    def place_card(self):
        """Beside the light where there is room: right, below, left, above; else in the middle."""
        width = CARD_WIDTH
        layout = self.card.layout()   # its wrapped words at the card's own width, never the last step's height
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else self.card.sizeHint().height()
        area = QRectF(self.rect()).adjusted(EDGE, EDGE, -EDGE, -EDGE)
        light = self.light
        if self.away:   # out of the player's way, bottom right
            x, y = area.right() - width, area.bottom() - height
        elif light.isEmpty():
            x, y = area.center().x() - width / 2, area.center().y() - height / 2
        elif light.right() + GAP + width <= area.right():
            x, y = light.right() + GAP, light.top()
        elif light.bottom() + GAP + height <= area.bottom():
            x, y = light.left(), light.bottom() + GAP
        elif light.left() - GAP - width >= area.left():
            x, y = light.left() - GAP - width, light.top()
        elif light.top() - GAP - height >= area.top():
            x, y = light.left(), light.top() - GAP - height
        else:
            x, y = area.center().x() - width / 2, area.bottom() - height
        x = min(max(x, area.left()), area.right() - width)
        y = min(max(y, area.top()), area.bottom() - height)
        self.card.setGeometry(round(x), round(y), width, round(height))
        if self.away:
            self.setMask(QRegion(self.card.geometry()))

    # Events -----------------------------------------------------------------------------------
    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize and self.isVisible():
            self.cover()
            self.glide.stop()
            self._moved(QRectF() if self.away else self.goal())
        return False

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close_tour()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.go_next()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if self.walk is not None and self.light.contains(event.position()):
            # A guide: the lit control is the player's to press, so a click on the light presses it.
            press = getattr(self.step, "press", None)
            spot = self.find(self.window, self.step.key)
            if press is not None:
                press(self.window)
            elif spot is not None and hasattr(spot, "click"):
                spot.click()
            event.accept()
            self._check_walk()
            return
        event.accept()   # the dimmed window takes no clicks: the tour only shows

    @ends_painters
    def paintEvent(self, event):
        if self.away:
            return   # only the card shows
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        shade = QPainterPath()
        shade.addRect(QRectF(self.rect()))
        if not self.light.isEmpty():
            hole = QPainterPath()
            hole.addRoundedRect(self.light, 14, 14)
            shade = shade.subtracted(hole)
        painter.fillPath(shade, QColor(6, 6, 8, 190))
        if not self.light.isEmpty():
            painter.setPen(QPen(QColor(COLORS["accent"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.light.adjusted(1, 1, -1, -1), 13, 13)
