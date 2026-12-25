"""A bar docked under a page: the one button the page is about, always in sight however long the page is (Save changes
under a world, Create world under New world)."""

from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget

from ..components import card, plain_canvas, reduces_motion


class DockedStrip(QWidget):
    """A row of the window's column under the page stack, never on top of the page: a scroll area with something over
    it repaints whole at every step. ``self.row`` takes what the bar shows."""

    HEIGHT = 84
    TOP = 8
    CARD = 60
    IN_MS, OUT_MS = 200, 140

    def __init__(self, stack, index, page, room=lambda height: None):
        """``room(height)``: how much of the window's bottom it takes, for the toasts (ToastHost.keep_free)."""
        super().__init__()
        self.stack, self.index, self.page, self.room = stack, index, page, room
        self.open = False
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        plain_canvas(self)
        self.card, layout = card(margins=(18, 0, 12, 0))
        self.card.setParent(self)
        self.row = QHBoxLayout()
        self.row.setSpacing(12)
        layout.addLayout(self.row)
        from ..frame_clock import ClockAnimation
        self.away = 0.0   # 1.0: the card is below the window's edge
        self.slide = ClockAnimation(self)
        self.slide.valueChanged.connect(self._slid)
        self.slide.finished.connect(self._settled)
        self.hide()

    def here(self):
        """Its page is the one on screen."""
        return self.stack.currentIndex() == self.index

    # Coming and going ---------------------------------------------------------------------------
    def fold(self, wanted):
        if wanted == self.open:
            return
        self.open = wanted
        self.room(self.HEIGHT - self.TOP if wanted else 0)
        self.slide.stop()
        if reduces_motion() or not self.stack.isVisible():
            self.away = 0.0 if wanted else 1.0
            self.setVisible(wanted)
            self.place()
            return
        if wanted and self.isHidden():
            self.away = 1.0
            self.setVisible(True)   # the page gets its new height once; only the card moves
        from PySide6.QtCore import QEasingCurve
        self.slide.setStartValue(self.away)
        self.slide.setEndValue(0.0 if wanted else 1.0)
        self.slide.setDuration(self.IN_MS if wanted else self.OUT_MS)
        self.slide.setEasingCurve(QEasingCurve.Type.OutCubic if wanted else QEasingCurve.Type.InCubic)
        self.slide.start()

    def put_away(self):
        """Gone at once: the page is about to change, and the page fade needs the stack at its full height."""
        self.slide.stop()
        self.open = False
        self.room(0)
        if not self.isHidden():
            self.hide()
            parent = self.parentWidget()
            if parent is not None and parent.layout() is not None:
                parent.layout().activate()

    def _slid(self, value):
        self.away = float(value)
        self.card.move(self.card.x(), self.card_top())   # only that: the page and its margins stay as they are

    def _settled(self):
        if not self.open:
            self.hide()

    def sides(self):
        """The page's own left and right margins, so the card is as wide as the cards above it."""
        from ..pages import Page
        area = self.stack.widget(self.index)
        content = self.page.findChild(Page)
        if content is None or not hasattr(area, "viewport"):
            return 32, 32
        gutter = max(0, area.width() - area.viewport().width())   # the scroll bar's room
        left, right = content.sides_for(max(1, self.width() - gutter))
        return left, right + gutter

    def place(self):
        left, right = self.sides()
        self.card.setGeometry(left, self.card_top(), max(1, self.width() - left - right), self.CARD)

    def card_top(self):
        return self.TOP + round(self.away * self.HEIGHT)

    def resizeEvent(self, event):   # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self.place()
