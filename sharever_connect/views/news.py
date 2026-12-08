"""News: updates and notes from the Sharever crew, newest first. Plain text only."""

from datetime import date

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import UNLIMITED, Pill, Reveal, button, card, label
from ..pages import header, page
from .feed import allowed_link

TAGS = {"release": ("Release", "accent"), "update": ("Update", "neutral"), "community": ("Community", "success")}
EMPTY = "No news right now. Check back soon."
CLAMP_LINES = 4
POINTS_SHOWN = 5   # points of a "what's new" shown before Read more
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")


def exact_date(day):
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def relative_date(day, today=None):
    days = ((today or date.today()) - day).days
    if days <= 0:
        return "Today"
    if days == 1:
        return "Yesterday"
    if days < 7:
        return f"{days} days ago"
    if days < 30:
        weeks = days // 7
        return "1 week ago" if weeks == 1 else f"{weeks} weeks ago"
    if days < 365:
        months = days // 30
        return "1 month ago" if months == 1 else f"{months} months ago"
    return exact_date(day)


def whats_new(layout, sections, limit=None):
    """Add "New / Better / Fixed" headings with short points to ``layout``. Returns the point labels.
    ``limit``: at most this many points in all (the rest stays behind "Read more")."""
    points = []
    for heading, items in sections:
        title = label(heading, "row-title")
        title.setAccessibleName(f"{heading}:")
        layout.addWidget(title)
        for item in items:
            point = label(f"•  {item}", "small", wrap=True)
            point.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(point)
            points.append((title, point))
    if limit is not None:
        for index, (title, point) in enumerate(points):
            point.setVisible(index < limit)
    return points


def open_link(url):
    """Open a feed link in the browser; anything outside Sharever's own pages is ignored."""
    return bool(url) and allowed_link(url) and QDesktopServices.openUrl(QUrl(url))


class NewsCard(QWidget):
    def __init__(self, item):
        super().__init__()
        self.item = item
        frame, layout = card(spacing=8, margins=(22, 18, 22, 18))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.tag = Pill(*TAGS.get(item.tag, TAGS["update"]))
        top.addWidget(self.tag)
        self.when = label(relative_date(item.date), "small")
        self.when.setToolTip(exact_date(item.date))
        self.when.setAccessibleName(f"Posted {exact_date(item.date)}")
        top.addWidget(self.when)
        top.addStretch()
        layout.addLayout(top)
        self.title = label(item.title, "section", wrap=True)
        layout.addWidget(self.title)
        self.body = label(item.body, "muted", wrap=True)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.setVisible(bool(item.body))
        layout.addWidget(self.body)
        self.points = whats_new(layout, item.sections, POINTS_SHOWN)
        actions = QHBoxLayout()
        actions.setSpacing(16)
        self.more = button("Read more", self.toggle, "link")
        actions.addWidget(self.more)
        self.open = button("Open", lambda: open_link(item.url), "link", "External")
        self.open.setToolTip(item.url)
        self.open.setVisible(bool(item.url) and allowed_link(item.url))
        actions.addWidget(self.open)
        actions.addStretch()
        layout.addLayout(actions)
        self.expanded = False
        self.motion = Reveal.of(self.body, floor=self.clamped_height())
        self.clamp()

    def line_height(self):
        return self.body.fontMetrics().lineSpacing()

    def clamped_height(self):
        return self.line_height() * CLAMP_LINES + 2

    def needs_more(self):
        if self.item.sections:
            return len(self.points) > POINTS_SHOWN
        width = max(self.width() - 44, 360)  # the card's inner width; the label's own may lag a layout pass
        # Half a line of slack: a body of exactly four lines fits and needs no "Read more".
        return self.body.heightForWidth(width) > self.clamped_height() + self.line_height() // 2

    def clamp(self):
        long = self.needs_more()
        self.more.setVisible(long)
        self.more.setText("Show less" if self.expanded else "Read more")
        if self.item.sections:
            shown = len(self.points) if self.expanded else POINTS_SHOWN
            headings = {}
            for index, (title, point) in enumerate(self.points):
                point.setVisible(index < shown)
                headings[title] = headings.get(title, False) or index < shown
            for title, visible in headings.items():
                title.setVisible(visible)
            return
        self.motion.floor = self.clamped_height()
        if self.motion.running:
            return  # the fold is on its way; it lands on the right height
        self.body.setMaximumHeight(UNLIMITED if self.expanded or not long else self.clamped_height())

    def toggle(self):
        self.expanded = not self.expanded
        self.more.setText("Show less" if self.expanded else "Read more")
        if self.needs_more() and not self.item.sections:
            self.motion.set_open(self.expanded)  # unfolds and folds the text smoothly
        self.clamp()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.clamp()


class NewsView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        header(layout, "News", "Updates and notes from the Sharever crew.")
        self.empty, empty_layout = card(spacing=6, margins=(24, 22, 24, 22))
        self.empty_text = label(EMPTY, "muted", wrap=True)
        empty_layout.addWidget(self.empty_text)
        layout.addWidget(self.empty)
        self.list = QVBoxLayout()
        self.list.setSpacing(12)
        layout.addLayout(self.list)
        layout.addStretch()
        self.cards = []
        self.shown = None
        if ctx.feed is not None:
            ctx.feed.changed.connect(self.refresh)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        feed = self.ctx.feed
        if feed is not None:
            feed.mark_seen()
            feed.refresh(opened=True)

    def refresh(self, *_):
        news = self.ctx.feed.feed.news if self.ctx.feed is not None else ()
        self.empty.setVisible(not news)
        if news == self.shown:
            return
        self.shown = news
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.cards = [NewsCard(item) for item in news]
        for entry in self.cards:
            self.list.addWidget(entry)
        if self.isVisible() and self.ctx.feed is not None:
            self.ctx.feed.mark_seen()
