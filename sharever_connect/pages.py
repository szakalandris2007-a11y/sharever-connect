"""Page scaffolding shared by every view."""

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from .components import TOKENS, card, divider, label, show_if

__all__ = ("page", "header", "surface", "divider", "Columns", "column")


PAGE_SIDE = 48          # a page's side margin in a normal window (Mossort's proportions)
NARROW_SIDE = 32        # ...and in a narrow one, where every pixel goes to the cards
NARROW_PAGE = 900       # a page narrower than this uses NARROW_SIDE
WIDE_PAGE = TOKENS["desktop"]["widePage"]   # a page this wide (and wider) shows two columns where it has them
MAX_CONTENT = TOKENS["desktop"]["maxContent"]   # in a very wide window the cards stop growing and sit centred: lines stay readable
FORM_PAGE = TOKENS["desktop"]["formPage"]   # a page of settings: switches stay near the words they belong to
# Round 2: every page's content is one column at most this wide, centred in a wide window; cards hug it.
CONTENT_COLUMN = TOKENS["desktop"]["contentColumn"]
# build13 (the owner: use the whole screen on a big display): a roomy page (Home, Worlds, Friends) lets its column
# grow past CONTENT_COLUMN once the page is wider than ROOMY_FROM, pixel for pixel, up to ROOMY_MAX: a
# maximized 2560-wide window shows four world cards instead of three in the middle. Reading pages keep their
# column, so lines stay readable.
ROOMY_FROM = 1700
ROOMY_MAX = 2400
# 20 Dec (the owner: maximized, the app looked squeezed into the middle): a reading page's column grows too, by
# three quarters of every pixel past READING_FROM, up to READING_MAX, so a maximized 1440p or 4K window shows
# no wide empty bands beside it while lines inside the cards stay readable.
READING_FROM = 1500
READING_MAX = 1640


def column_width(page_width, max_width, roomy):
    """The content column of a page ``page_width`` wide."""
    if max_width != CONTENT_COLUMN:
        return max_width
    reading = min(READING_MAX, CONTENT_COLUMN + max(0, page_width - READING_FROM) * 3 // 4)
    if not roomy:
        return reading
    # Never narrower than a reading page: in a maximized 1080p window every page starts at the same line.
    return max(reading, min(ROOMY_MAX, CONTENT_COLUMN + max(0, page_width - ROOMY_FROM)))


class Page(QWidget):
    """A view's page with PAGE_SIDE margins. Round 2: its content stops growing at CONTENT_COLUMN (or its own
    ``max_width``) and sits centred in a wider window."""

    max_width = CONTENT_COLUMN
    roomy = False   # the column grows on a big screen (column_width)
    flush = False   # a page inside another page (a world page's Live tab): no margins of its own

    def content_minimum(self):
        """The narrowest the content can be, without the page's own side margins."""
        layout = self.layout()
        margins = layout.contentsMargins()
        return max(0, layout.totalMinimumSize().width() - margins.left() - margins.right())

    def minimumSizeHint(self):
        # Never depends on the page's present width. The centring margins grow with the width; if they counted,
        # a page whose content was wider than its column asked to be wider each time it was made wider, and
        # the scroll area's resize, re-entered from inside itself, ran out of stack (the build9 Settings crash).
        hint = super().minimumSizeHint()
        if self.layout() is None or self.flush:
            return hint
        # Its height is what it needs at the width it gets (height for width). The minimum of a card that wraps is its
        # height at its narrowest: counted here, New world ended in 60 to 100 px of nothing (25 Dec).
        return QSize(self.content_minimum() + 2 * NARROW_SIDE,
                     0 if self.layout().hasHeightForWidth() else hint.height())

    def sides_for(self, width):
        """(left, right) margins of the page at ``width``: the content column centred, never narrower than its
        content. The sidebar fold asks it for the width the page will have, to slide its picture to where the
        column will really be."""
        least = PAGE_SIDE if width >= NARROW_PAGE else NARROW_SIDE
        column = column_width(width, self.max_width, self.roomy) if self.max_width else width
        limit = max(column, self.content_minimum())   # content wider than its column still fits
        side = max(least, (width - limit) // 2)
        return side, max(side, width - limit - side)   # an odd pixel goes right, not into the page

    def resizeEvent(self, event):
        super().resizeEvent(event)
        layout = self.layout()
        if layout is not None and not self.flush:
            side, right = self.sides_for(self.width())
            margins = layout.contentsMargins()
            if (margins.left(), margins.right()) != (side, right):
                layout.setContentsMargins(side, margins.top(), right, margins.bottom())


def page(max_width=None, roomy=False):
    widget = Page()
    widget.max_width = max_width or CONTENT_COLUMN
    widget.roomy = roomy
    widget.setObjectName("page")
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(PAGE_SIDE, 32, PAGE_SIDE, 48)   # Mossort: 32 top, 48 bottom
    layout.setSpacing(22)
    return widget, layout


def header(layout, title, subtitle="", eyebrow=""):
    """A large title with a small spaced-out eyebrow after it and a one-line summary on the left (Mossort's page
    header); returns the title, the summary and the right-hand action row. The eyebrow stood above the title: it
    pushed the title lower on some pages than on others."""
    bar = QHBoxLayout()
    bar.setSpacing(10)
    words = QVBoxLayout()
    words.setSpacing(6)
    heading = label(title, "title")
    heading.eyebrow = None
    if eyebrow:
        line = QHBoxLayout()
        line.setSpacing(16)
        line.addWidget(heading)
        heading.eyebrow = label(eyebrow.upper(), "eyebrow")
        heading.eyebrow.setObjectName("eyebrow")
        line.addWidget(heading.eyebrow, 0, Qt.AlignmentFlag.AlignVCenter)
        line.addStretch(1)
        words.addLayout(line)
    else:
        words.addWidget(heading)
    bar.addLayout(words, 1)
    actions = QHBoxLayout()
    actions.setSpacing(10)
    bar.addLayout(actions)
    bar.setAlignment(actions, Qt.AlignmentFlag.AlignTop)
    block = QVBoxLayout()
    block.setSpacing(6)
    block.addLayout(bar)
    summary = label(subtitle, "page-subtitle", wrap=True)   # under the buttons too: the whole row's width is its own
    show_if(summary, bool(subtitle))
    block.addWidget(summary)
    layout.addLayout(block)
    layout.addSpacing(8)
    return heading, summary, actions


def surface():
    """Compatibility helper for panels that build their own card."""
    widget, layout = card(spacing=9, margins=(22, 18, 22, 18))
    return widget, layout


def framed(widget):
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(widget)
    return frame


def column(spacing=16):
    """A plain holder for one group of cards in a Columns arrangement."""
    holder = QWidget()
    layout = QVBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return holder, layout


class Columns(QObject):
    """Groups of cards in one column, or in two side by side once ``watched`` is WIDE_PAGE wide or wider.

    ``narrow`` lists the groups top to bottom; ``wide`` gives each group its (row, column, row span) in two
    columns. Groups are only moved, never rebuilt, so nothing on them is lost when the window is resized."""

    def __init__(self, watched, narrow, wide, stretch=(3, 2), spacing=16, wide_at=None, even_rows=False):
        super().__init__(watched)
        self.even_rows = even_rows   # side by side cards take the taller one's height (a grid of cards)
        self.wide_at = wide_at or WIDE_PAGE
        self.watched, self.narrow, self.wide_places, self.stretch = watched, narrow, wide, stretch
        self.holder = QWidget()
        self.grid = QGridLayout(self.holder)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(spacing)
        self.grid.setVerticalSpacing(spacing)
        self.wide = None
        watched.installEventFilter(self)
        if watched.parentWidget() is not None:
            watched.parentWidget().installEventFilter(self)
        self.arrange(False)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.arrange(self.room() >= self.wide_at)
        elif event.type() == QEvent.Type.ParentChange and watched is self.watched:
            parent = watched.parentWidget()
            if parent is not None:
                parent.installEventFilter(self)   # the scroll area's viewport, once the page is put in one
        return False

    def room(self):
        """The width there is to show: inside a scroll area its viewport's, never the page's own, which two
        columns can hold wider than the window (and then it would never go back to one)."""
        parent = self.watched.parentWidget()
        if parent is not None and parent.objectName() == "qt_scrollarea_viewport":
            return min(self.watched.width(), parent.width())
        return self.watched.width()

    def arrange(self, wide):
        if wide == self.wide:
            return
        self.wide = wide
        for group in self.narrow:
            self.grid.removeWidget(group)
        for index in range(4):
            self.grid.setRowStretch(index, 0)
            self.grid.setColumnStretch(index, 0)
        if wide:
            for group, (row, col, span) in self.wide_places.items():
                if self.even_rows:
                    self.grid.addWidget(group, row, col, span, 1)
                else:
                    self.grid.addWidget(group, row, col, span, 1, Qt.AlignmentFlag.AlignTop)   # cards keep their height
            last = max(row + span for row, _, span in self.wide_places.values())
            self.grid.setRowStretch(last, 1)   # spare height below, never inside the cards
            self.grid.setColumnStretch(0, self.stretch[0])
            self.grid.setColumnStretch(1, self.stretch[1])
        else:
            for row, group in enumerate(self.narrow):
                self.grid.addWidget(group, row, 0)
            self.grid.setColumnStretch(0, 1)


class CardGrid(QWidget):
    """Cards in a grid that fills the page: three a line from ``wide`` px, two from ``medium``, else one
    (Mossort step 4: a wide window gets more cards a line, never one long column)."""

    def __init__(self, spacing=28, wide=1180, medium=640):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(spacing)
        self.grid.setVerticalSpacing(spacing)
        self.items = []
        self.wide, self.medium = wide, medium
        self.columns = None

    def add(self, widget):
        self.items.append(widget)
        self.columns = None
        self.arrange()
        return widget

    def column_count(self):
        width = self.width() if self.width() > 100 else self.medium
        return 3 if width >= self.wide else 2 if width >= self.medium else 1

    def arrange(self):
        columns = self.column_count()
        if columns == self.columns:
            return
        self.columns = columns
        for widget in self.items:
            self.grid.removeWidget(widget)
        for index in range(4):
            self.grid.setColumnStretch(index, 1 if index < columns else 0)
        for index, widget in enumerate(self.items):
            self.grid.addWidget(widget, index // columns, index % columns)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()
