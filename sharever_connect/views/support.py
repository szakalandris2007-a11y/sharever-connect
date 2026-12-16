"""Support Sharever (build13, András: "free forever, only support"). Sharever is free, forever: no Pro version,
no subscription. The page, in András's own voice: a hero with that promise, a ring with what support has come
in and the 10 % of it given to charity and nature, the ways to help (always in view), then the details under
folds: where the money goes, the 10 % for good with its receipts, the supporters, and why it's free.

The figures come from one data file (support_data); nothing is ever made up. Support is optional and happens
on external pages; nothing here takes payment details. A nod to the tools it was built with lives in ☰ → About.
"""

import math

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QTimer, QUrl, Qt
from PySide6.QtGui import (QColor, QDesktopServices, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .. import brand
from ..components import COLORS, IconTile, button, card, divider, label, reduces_motion, set_shown
from ..pages import page

# One place for the external pages. A card is skipped when its URL is empty.
SUPPORT_LINKS = {
    "patreon": "https://www.patreon.com/cw/sharever",
    "coffee": "https://buymeacoffee.com/sharever",
    "github": "https://github.com/sponsors/szakalandris2007-a11y",
}
SOURCE_URL = "https://github.com/szakalandris2007-a11y/sharever-connect"

# The two places to give money (build13: the only money links on this page).
OPTIONS = (
    ("patreon", "Patreon", "Chip in monthly", "Open Patreon"),
    ("coffee", "Buy Me a Coffee", "One-off or monthly", "Open Buy Me a Coffee"),
)
SITE_LINK = "https://sharever.app"

EYEBROW = "Support Sharever"
TITLE = "Sharever is free. Forever."
HERO_TEXT = ("No Pro version, no subscription, no premium dinos. If you want to help keep the lights on, "
             "here's how.")
RING_TITLE = "Support so far"
RING_EMPTY = "First report coming soon"
RING_EMPTY_TEXT = ("Nothing to count yet. Once support comes in, you'll see the total here, and how much of it "
                   "went to charity and nature.")
GIVE_LINE = "10% of everything that comes in goes to charity and nature. Every cent and every receipt, right here."
HELP_TITLE = "Ways to help"
MONEY_TEXT = "Chip in if you can. Payments happen on those pages; no payment details ever pass through Sharever."
NOT_MONEY_TEXT = "Money's not the only way. These help just as much:"
AMOUNT_COMING = "amount coming"
COSTS_TEXT = "What it takes to keep Sharever running each month. No salary in here, just the bills."
GOOD_TEXT = ("10% of all support goes to charity and nature. Here's where it went, with the official papers to "
             "prove it.")
GOOD_EMPTY = "The first receipt will be here."
SUPPORTERS_TEXT = "The people who chip in and want their name up. Thank you, every one of you."
SUPPORTERS_EMPTY = "No names yet. Support Sharever and tell me you'd like to be listed, and yours goes up here first."
WHY_FREE = (
    "Playing with your friends shouldn't come with a monthly bill. That's the whole point of Sharever.",
    "Your own PCs do the hosting, so there's no server farm I'd have to charge you for.",
    "If Sharever gets you playing together, that's the win. Support is a bonus, never a ticket.",
)
THANKS = ("Thank you for playing, testing, and forgiving the occasional misbehaving dino. Let's keep Sharever, "
          "and the planet, going together.")


def heart_path(center, size):
    """A heart outline centred on ``center`` that fits in a ``size`` square."""
    x, y, s = center.x(), center.y(), size / 24
    path = QPainterPath(QPointF(x, y + 8 * s))
    path.cubicTo(x - 10 * s, y + 2 * s, x - 8 * s, y - 9 * s, x, y - 4.5 * s)
    path.cubicTo(x + 8 * s, y - 9 * s, x + 10 * s, y + 2 * s, x, y + 8 * s)
    return path


class Motion(QWidget):
    """A widget with a clock that runs only while it is on screen and motion is allowed."""

    def __init__(self):
        super().__init__()
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.update)
        self.static = True

    def showEvent(self, event):
        super().showEvent(event)
        self.static = reduces_motion()
        if not self.static:
            self.clock.start()
            self.timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def seconds(self):
        return 0.0 if self.static or not self.clock.isValid() else self.clock.elapsed() / 1000


class Heart(Motion):
    """Crimson heart in a soft ring with a slow pulse."""

    def __init__(self, size=96):
        super().__init__()
        self.setFixedSize(size, size)
        self.setAccessibleName("Heart")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(self.width() / 2, self.height() / 2)
        beat = 0.5 + 0.5 * math.sin(self.seconds() * 2 * math.pi / 2.4)
        radius = self.width() / 2 - 4
        glow = QRadialGradient(center, radius)
        glow.setColorAt(0, QColor(232, 54, 70, int(60 + 40 * beat)))
        glow.setColorAt(1, QColor(232, 54, 70, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(center, radius, radius)
        ring = QColor(COLORS["accent"])
        ring.setAlphaF(0.55)
        painter.setPen(QPen(ring, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, radius * 0.72, radius * 0.72)
        scale = 1 + 0.06 * beat
        painter.setPen(QPen(QColor(COLORS["accentHighlight"]), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        fill = QColor(COLORS["accent"])
        fill.setAlphaF(0.22)
        painter.setBrush(fill)
        painter.drawPath(heart_path(center, self.width() * 0.42 * scale))


def paint_name(painter, name, center):
    """A tool's name in a small crimson-outlined pill: plain text, no third-party marks."""
    font = painter.font()
    font.setPixelSize(12)
    font.setWeight(font.Weight.DemiBold)
    painter.setFont(font)
    width = painter.fontMetrics().horizontalAdvance(name) + 20
    box = QRectF(center.x() - width / 2, center.y() - 13, width, 26)
    stroke = QColor(COLORS["accent"])
    stroke.setAlphaF(0.55)
    painter.setPen(QPen(stroke, 1.2))
    painter.setBrush(QColor("#24161A"))
    painter.drawRoundedRect(box, 13, 13)
    painter.setPen(QColor(COLORS["accentHighlight"]))
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, name)


class Orbit(Motion):
    """The three tools' names circling the Sharever mark, slowly."""

    KINDS = ("Claude", "ChatGPT", "Lovable")
    PERIOD = 36.0  # seconds per turn

    def __init__(self, scale=1.0):
        super().__init__()
        self.scale = scale
        self.setFixedSize(int(230 * scale), int(190 * scale))
        self.setAccessibleName("Claude, ChatGPT and Lovable around the Sharever mark")
        self.mark = brand.pixmap(40)   # the Sharever icon at the centre

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(self.width() / 2, self.height() / 2)
        painter.translate(center)
        painter.scale(self.scale, self.scale)
        painter.translate(-115, -95)
        center = QPointF(115, 95)
        track = QColor(COLORS["border"])
        painter.setPen(QPen(track, 1, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        rx, ry = 86, 66
        painter.drawEllipse(center, rx, ry)
        painter.drawPixmap(QPointF(center.x() - 20, center.y() - 20), self.mark)
        turn = self.seconds() / self.PERIOD * 2 * math.pi
        for index, kind in enumerate(self.KINDS):
            angle = turn + index * 2 * math.pi / 3 - math.pi / 2
            spot = QPointF(center.x() + rx * math.cos(angle), center.y() + ry * math.sin(angle))
            paint_name(painter, kind, spot)


def icon_row(glyph, title, detail):
    """A plain row: an icon tile, then a title (when there is one) over its words."""
    line = QWidget()
    row = QHBoxLayout(line)
    row.setContentsMargins(0, 9, 0, 9)
    row.setSpacing(16)
    row.addWidget(IconTile(glyph, 40), 0, Qt.AlignmentFlag.AlignTop)
    words = QVBoxLayout()
    words.setSpacing(2)
    if title:
        words.addWidget(label(title, "row-heading"))
    words.addWidget(label(detail, "muted" if title else "body", wrap=True))
    row.addLayout(words, 1)
    return line


class SupportButton:
    """One external support page: a button in the Support Sharever card."""

    def __init__(self, title, detail, action_text, url, open_url, kind="secondary", glyph="External"):
        self.button = button(title, lambda: open_url(url), kind, glyph)
        self.button.setToolTip(f"{detail}. Opens {url}")
        self.button.setAccessibleName(f"{action_text} in your browser")
        self.url = url


class BehindTheMachine(QWidget):
    """A tip of the hat to the tools Sharever was built with (☰ → About; Mossort review: off the Support page)."""

    def __init__(self):
        super().__init__()
        inner = QHBoxLayout(self)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(16)
        text = QVBoxLayout()
        text.setSpacing(4)
        text.addWidget(label("BEHIND THE MACHINE", "eyebrow"))
        text.addWidget(label("Built with Claude, ChatGPT and Lovable. Endless architectural debates, zero cloud "
                             "markups, and one shared mission: play together, host together.", "small", wrap=True))
        self.community = label("Powered by players.", "row-title")
        text.addWidget(self.community)
        inner.addLayout(text, 1)
        self.orbit = Orbit(0.62)
        inner.addWidget(self.orbit, 0, Qt.AlignmentFlag.AlignVCenter)


SHADE = "#2A0A0E"
PARA = (26, -8, 176)      # right, bottom, size (design review)
RAPTOR = (218, 8, 88)
HEART = (150, 26, 190)    # right, top, size: the heart icon in the accent at 22 %


class SupportHero(QFrame):
    """The page's hero card: the promise on the left; on the right, clipped to the card, a faint heart, a
    parasaur and a raptor, over a shade from the card's colour to dark red. Drawn once per size."""

    _pictures = {}

    def __init__(self):
        super().__init__()
        self.setObjectName("hero")
        self.setMinimumHeight(196)
        # Only as tall as its words or its art: a tall window's spare height goes below the page, not into
        # the card (build9 feedback: about 550 px of empty card at 2560 x 1440).
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.setAccessibleName("A heart, a parasaur and a raptor")

    def picture(self):
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), ratio)
        picture = self._pictures.get(key)
        if picture is None:
            if len(self._pictures) > 16:
                self._pictures.clear()
            picture = QPixmap(self.size() * ratio)
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            painter = QPainter(picture)
            self.draw(painter, ratio)
            painter.end()
            self._pictures[key] = picture
        return picture

    def draw(self, painter, ratio):
        from ..components import Emblem
        from ..theme import filled_pixmap
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = self.width(), self.height()
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 15, 15)
        painter.setClipPath(shape)
        # The card's own colour to dark red, dithered so the 19 levels between them show no stripes.
        from ..theme import dithered_gradient
        from ..components import SURFACES
        shade = dithered_gradient(round(width * ratio), round(height * ratio), QPointF(0, 0),
                                  QPointF(round(width * ratio), 0), ((0, SURFACES["hero"]), (1, SHADE)))
        shade.setDevicePixelRatio(ratio)
        painter.drawImage(QPointF(0, 0), shade)
        right, top, size = HEART
        heart = filled_pixmap("heart", "accent", size, max(2.0, ratio))
        if heart is not None:
            painter.setOpacity(0.22)
            painter.drawPixmap(QPointF(width - right - size, top), heart)
            painter.setOpacity(1.0)
        for emblem, (right, bottom, size) in (("raptor", RAPTOR), ("para", PARA)):
            Emblem.renderer(emblem, False).render(painter, QRectF(width - right - size, height - bottom - size,
                                                                  size, size))

    TEXT_WIDTH = 520
    text = None   # the hero's words: their width is set here, so their wrapped height is measured right

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.text is not None:
            margins = self.layout().contentsMargins()
            width = min(self.TEXT_WIDTH, self.width() - margins.left() - margins.right())
            self.text.setFixedSize(width, self.text.heightForWidth(width))

    def paintEvent(self, event):
        super().paintEvent(event)
        from .. import hero_art
        from ..theme import blit
        if hero_art.ART == "current":
            blit(QPainter(self), self.picture())
            return
        text_right = None
        if self.text is not None and self.layout() is not None:
            text_right = self.layout().contentsMargins().left() + self.text.width()
        art = hero_art.picture(hero_art.ART, "support", self.width(), self.height(), self.devicePixelRatioF(),
                               text_right)
        if art is not None:
            blit(QPainter(self), art)


def support_row(glyph, title, text, chip=None):
    """One full-width row: a 52 px tile, a title (and a chip) over muted words, room for buttons on the right.
    Returns the row, its words column and its button column."""
    frame = QFrame()
    frame.setObjectName("card")
    row = QHBoxLayout(frame)
    row.setContentsMargins(20, 14, 20, 14)
    row.setSpacing(18)
    tile = IconTile(glyph, 52)
    tile.setProperty("big", True)
    row.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
    words_box = QWidget()
    words_box.setMaximumWidth(640)
    words = QVBoxLayout(words_box)
    words.setContentsMargins(0, 0, 0, 0)
    words.setSpacing(4)
    head = QHBoxLayout()
    head.setSpacing(10)
    head.addWidget(label(title, "support-title"))
    if chip:
        head.addWidget(label(chip, "chip"), 0, Qt.AlignmentFlag.AlignVCenter)
    head.addStretch(1)
    words.addLayout(head)
    words.addWidget(label(text, "muted", wrap=True))
    row.addWidget(words_box, 1)
    row.addStretch(0)
    actions = QHBoxLayout()
    actions.setSpacing(10)
    row.addLayout(actions)
    row.setAlignment(actions, Qt.AlignmentFlag.AlignVCenter)
    return frame, words, actions


def discord_button(parent, discord=None):
    """Discord: copies my Discord name (there is no invite link yet), and says so for a moment."""
    from .welcome import DISCORD
    name = DISCORD if discord is None else discord
    widget = button("Copy Discord name", None, "secondary", "discord")
    widget.setToolTip(f"Copy my Discord name ({name})")
    widget.setAccessibleName(f"Copy my Discord name, {name}")

    def copy():
        QGuiApplication.clipboard().setText(name)
        widget.setText("Copied")
        QTimer.singleShot(2400, widget, lambda: widget.setText("Copy Discord name"))

    widget.clicked.connect(copy)
    set_shown(widget, bool(name))   # never a window of its own before a layout takes it
    return widget


class Ring(QWidget):
    """Support so far as a ring: the whole ring is what came in, the bright slice the share given to charity
    and nature. Before there is a first report: an empty track, no numbers. Drawn on demand, never animated."""

    SIZE = 132
    WIDTH = 16

    def __init__(self, data):
        super().__init__()
        self.data = data
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAccessibleName(self.describe())

    def describe(self):
        data = self.data
        if not data.reported:
            return RING_EMPTY
        return f"{data.money(data.received)} received, {data.money(data.given)} given to charity and nature"

    def share(self):
        data = self.data
        return min(1.0, data.given / data.received) if data.reported else 0.0

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        inset = self.WIDTH / 2 + 1
        box = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        track = QColor(COLORS["border"])
        painter.setPen(QPen(track, self.WIDTH, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        painter.drawEllipse(box)
        if self.data.reported:
            whole = QColor(COLORS["accent"])
            whole.setAlphaF(0.45)
            painter.setPen(QPen(whole, self.WIDTH, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            painter.drawEllipse(box)
            span = round(-360 * 16 * self.share())
            painter.setPen(QPen(QColor("#4ADE80"), self.WIDTH, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            painter.drawArc(box, 90 * 16, span)
        painter.setPen(QColor(COLORS["text"] if self.data.reported else COLORS["muted"]))
        font = painter.font()
        font.setPixelSize(15 if self.data.reported else 12)
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        word = f"{round(100 * self.data.give_share)}%" + chr(10) + "for good" if self.data.reported else "Soon"
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, word)


def fact_row(title, value, detail=""):
    """A row inside a fold: a title (and a muted line) on the left, a value on the right."""
    line = QWidget()
    row = QHBoxLayout(line)
    row.setContentsMargins(0, 10, 0, 10)
    row.setSpacing(16)
    words = QVBoxLayout()
    words.setSpacing(2)
    words.addWidget(label(title, "row-heading"))
    if detail:
        words.addWidget(label(detail, "small", wrap=True))
    row.addLayout(words, 1)
    if value is not None:
        amount = label(value, "muted")
        amount.setObjectName("supportValue")
        row.addWidget(amount, 0, Qt.AlignmentFlag.AlignVCenter)
    return line


def note_row(text):
    line = QWidget()
    row = QVBoxLayout(line)
    row.setContentsMargins(0, 10, 0, 10)
    row.addWidget(label(text, "muted", wrap=True))
    return line


class SupportView(QWidget):
    def __init__(self, ctx, open_url=None, data=None):
        super().__init__()
        from .. import support_data
        from ..components import FoldCard
        self.ctx = ctx
        self.open_url = open_url or self.open_external
        self.data = data = data if data is not None else support_data.load()
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)

        # The hero card: the promise, in András's words, and the art on the right.
        self.hero = SupportHero()
        hero = QVBoxLayout(self.hero)
        hero.setContentsMargins(32, 28, 32, 28)
        hero.setSpacing(8)
        eyebrow = label(EYEBROW.upper(), "eyebrow")
        eyebrow.setObjectName("eyebrow")
        hero.addWidget(eyebrow)
        self.heading = label(TITLE, "support-hero")
        hero.addWidget(self.heading)
        self.subtitle = label(HERO_TEXT, "page-subtitle", wrap=True)
        self.hero.text = self.subtitle
        hero.addWidget(self.subtitle)
        hero.addStretch(1)
        layout.addWidget(self.hero)
        layout.addSpacing(16 - layout.spacing())

        # Always in view: support so far (the ring) beside the ways to help.
        from PySide6.QtWidgets import QBoxLayout
        self.top = top = QBoxLayout(QBoxLayout.Direction.LeftToRight)   # one under the other when narrow
        top.setSpacing(16)
        self.report_card, report = card(spacing=10, margins=(24, 20, 24, 20))
        report.addWidget(label(RING_TITLE, "card-title"))
        ring_row = QHBoxLayout()
        ring_row.setSpacing(22)
        self.ring = Ring(data)
        ring_row.addWidget(self.ring, 0, Qt.AlignmentFlag.AlignVCenter)
        figures = QVBoxLayout()
        figures.setSpacing(6)
        if data.reported:
            share = round(100 * data.give_share)
            self.received = label(data.money(data.received), "support-title")
            figures.addWidget(label("Support received", "small"))
            figures.addWidget(self.received)
            figures.addSpacing(4)
            figures.addWidget(label(f"Given to charity and nature ({share}%)", "small"))
            self.given = label(data.money(data.given), "support-title")
            figures.addWidget(self.given)
            if data.as_of:
                figures.addWidget(label(f"As of {data.as_of}", "small"))
        else:
            self.received = self.given = None
            figures.addWidget(label(RING_EMPTY, "row-heading"))
            figures.addWidget(label(RING_EMPTY_TEXT, "muted", wrap=True))
        figures.addStretch(1)
        ring_row.addLayout(figures, 1)
        report.addLayout(ring_row)
        report.addWidget(label(GIVE_LINE, "small", wrap=True))
        top.addWidget(self.report_card, 1)

        self.help_card, helping = card(spacing=10, margins=(24, 20, 24, 20))
        helping.addWidget(label(HELP_TITLE, "card-title"))
        helping.addWidget(label(MONEY_TEXT, "muted", wrap=True))
        money = QHBoxLayout()
        money.setSpacing(10)
        self.options = {}
        for index, (key, title, detail, action) in enumerate(OPTIONS):
            url = SUPPORT_LINKS.get(key, "")
            if not url:
                continue
            # The first is the page's one crimson button.
            option = SupportButton(f"{title} · {detail}", detail, action, url, self.open_url,
                                   "primary" if index == 0 else "secondary", "Heart" if index == 0 else "gift")
            self.options[key] = option
            money.addWidget(option.button)
        money.addStretch(1)
        helping.addLayout(money)
        helping.addSpacing(4)
        helping.addWidget(label(NOT_MONEY_TEXT, "muted", wrap=True))
        others = QGridLayout()
        others.setHorizontalSpacing(10)
        others.setVerticalSpacing(10)
        self.tell = button("Tell a friend", self.copy_site_link, "secondary", "Share")
        self.tell.setToolTip(f"Copy {SITE_LINK} to send to a friend")
        self.tell.setAccessibleName("Tell a friend: copy the sharever.app link")
        self.report = button("Report a problem", self.report_problem, "secondary", "bug")
        self.discord = discord_button(self)
        self.star = button("Star on GitHub", lambda: self.open_url(SOURCE_URL), "secondary", "External")
        self.star.setToolTip(f"Opens {SOURCE_URL}")
        self.star.setAccessibleName("Star Sharever Connect on GitHub, in your browser")
        for index, widget_ in enumerate((self.tell, self.report, self.discord, self.star)):
            others.addWidget(widget_, index // 2, index % 2)
        helping.addLayout(others)
        helping.addStretch(1)
        top.addWidget(self.help_card, 1)
        layout.addLayout(top)

        # The details, folded.
        folds = QVBoxLayout()
        folds.setSpacing(12)
        total = data.costs_total
        cost_rows = [fact_row(cost.name, data.money(cost.monthly) or AMOUNT_COMING, cost.what) for cost in data.costs]
        cost_rows.append(fact_row("Total each month", data.money(total) if total is not None else AMOUNT_COMING))
        self.costs = FoldCard("file", "Where the money goes",
                              f"{len(data.costs)} monthly costs · " + (data.money(total) if total is not None
                                                                       else "amounts coming"),
                              rows=[note_row(COSTS_TEXT)] + cost_rows)
        good_rows = [note_row(GOOD_TEXT)]
        for organisation in data.organisations:
            good_rows.append(fact_row(organisation.name, None, organisation.what))
        for document in data.documents:
            detail = " · ".join(part for part in (document.date, document.organisation) if part)
            good_rows.append(fact_row(document.title, data.money(document.amount), detail))
        if not data.documents:
            good_rows.append(note_row(GOOD_EMPTY))
        count = len(data.documents)
        self.good = FoldCard("leaf", "The 10% for good",
                             f"{count} receipt{'' if count == 1 else 's'}" if count else "First receipt coming",
                             rows=good_rows)
        names = [fact_row(name, None) for name in data.supporters]
        self.supporters = FoldCard("users", "Supporters",
                                   f"{len(names)} name{'' if len(names) == 1 else 's'}" if names else "Be the first",
                                   rows=[note_row(SUPPORTERS_TEXT)] + names if names else [note_row(SUPPORTERS_EMPTY)])
        self.why = FoldCard("Heart", "Why free forever?", "Three short reasons",
                            rows=[note_row(line) for line in WHY_FREE])
        self.folds = (self.costs, self.good, self.supporters, self.why)
        for fold in self.folds:
            folds.addWidget(fold)
        layout.addLayout(folds)
        self.cards = (self.report_card, self.help_card) + self.folds

        layout.addSpacing(12 - layout.spacing())
        self.thanks = label(THANKS, "muted", wrap=True)
        self.thanks.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.thanks)
        layout.addStretch()

    NARROW = 900   # below this page width the ring and the ways to help stack

    def resizeEvent(self, event):
        super().resizeEvent(event)
        from PySide6.QtWidgets import QBoxLayout
        wanted = (QBoxLayout.Direction.TopToBottom if self.width() < self.NARROW
                  else QBoxLayout.Direction.LeftToRight)
        if self.top.direction() != wanted:
            self.top.setDirection(wanted)

    def copy_site_link(self):
        QGuiApplication.clipboard().setText(SITE_LINK)
        self.tell.setText("Link copied")
        QTimer.singleShot(2400, self.tell, lambda: self.tell.setText("Tell a friend"))

    def report_problem(self):
        window = self.window()
        if hasattr(window, "report_problem"):
            window.report_problem()

    def open_external(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            from ..components import dialog
            dialog(self.window(), "Couldn’t open your browser", f"Open {url} in your browser.", warning=True)
