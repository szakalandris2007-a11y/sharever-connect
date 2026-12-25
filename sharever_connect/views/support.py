"""Support Sharever (build13, the owner: "free forever, only support"). Sharever is free, forever: no Pro version,
no subscription. The page, in the owner's own voice: a hero with that promise, a ring with how much of the
monthly costs support covers, the ways to help (always in view), then the details under folds: where the money
goes, the supporters, and why it's free. All support goes to keeping Sharever running (the owner, 19 Dec).

The figures come from one data file (support_data); nothing is ever made up. Support is optional and happens
on external pages; nothing here takes payment details. A nod to the tools it was built with lives in ☰ → About.
"""

import math

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QTimer, QUrl, Qt
from PySide6.QtGui import (QColor, QDesktopServices, QGuiApplication, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .. import brand
from ..components import COLORS, button, card, hinted, label, plain_tip, reduces_motion, set_shown
from ..pages import page
from ..painting import ends_painters
from .parts import Tiles, tile
from .picture_tiles import EvenTiles, PictureChoice
from .welcome import DISCORD

# One place for the external pages. A card is skipped when its URL is empty.
SUPPORT_LINKS = {
    "patreon": "https://www.patreon.com/cw/sharever",
    "coffee": "https://buymeacoffee.com/sharever",
    "github": "https://github.com/sponsors/szakalandris2007-a11y",
}
SOURCE_URL = "https://github.com/szakalandris2007-a11y/sharever-connect"

# The two places to give money (build13: the only money links on this page).
OPTIONS = (
    ("patreon", "Patreon", "Monthly", "Open Patreon"),
    ("coffee", "Buy Me a Coffee", "One-off or monthly", "Open Buy Me a Coffee"),
)
SITE_LINK = "https://sharever.app"

EYEBROW = "Support Sharever"
TITLE = "Sharever is free. Forever."
HERO_TEXT = "No Pro version, no subscription, no premium dinos."
RING_TITLE = "Support so far"
RING_EMPTY = "First report coming soon"
GIVE_LINE = "It keeps Sharever running: the servers, the tools and my time."
MONEY_TEXT = "You pay on those pages. No payment details ever pass through Sharever."
NOT_MONEY_TEXT = "These help just as much"
SUPPORTERS_EMPTY = "No names yet. Tell me if you’d like yours here."
WHY_FREE = "Your own PCs do the hosting, so there’s no server farm to pay for. Support is a bonus, never a ticket."
DISCORD_WORDS = "Copy Discord name"
TOP_HEIGHT = 178
COST_ICONS = {"Claude Max": "spark", "ChatGPT Plus": "chat", "Lovable": "window", "Relay server": "globe",
              "sharever.app domain": "tag"}
THANKS = "Thank you for playing, testing, and forgiving the occasional misbehaving dino."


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

    @ends_painters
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

    @ends_painters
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

    @ends_painters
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

    @ends_painters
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


def discord_button(parent, discord=None, words=None):
    """Discord: copies my Discord name (there is no invite link yet), and says so for a moment. ``words``: what
    the button says (Help's card shows the name itself, 21 Dec)."""
    from .welcome import DISCORD
    name = DISCORD if discord is None else discord
    words = words or "Copy Discord name"
    widget = button(words, None, "secondary", "discord")
    widget.setToolTip(f"Copy my Discord name ({name})")
    widget.setAccessibleName(f"Copy my Discord name, {name}")

    def copy():
        QGuiApplication.clipboard().setText(name)
        widget.setText("Copied")
        QTimer.singleShot(2400, widget, lambda: widget.setText(words))

    widget.clicked.connect(copy)
    set_shown(widget, bool(name))   # never a window of its own before a layout takes it
    return widget


class Ring(QWidget):
    """How much of this month's costs support covers, as a ring filled that far. Before there is a first
    report: an empty track, no numbers. Drawn on demand, never animated."""

    SIZE = 104
    WIDTH = 12

    def __init__(self, data):
        super().__init__()
        self.data = data
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAccessibleName(self.describe())

    def describe(self):
        data = self.data
        if not data.reported:
            return RING_EMPTY
        covered = data.covered
        words = f"{data.money(data.received)} received"
        return words if covered is None else f"{words}, {round(100 * covered)}% of this month's costs covered"

    def share(self):
        return (self.data.covered or 0.0) if self.data.reported else 0.0

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        inset = self.WIDTH / 2 + 1
        box = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        track = QColor(COLORS["border"])
        painter.setPen(QPen(track, self.WIDTH, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        painter.drawEllipse(box)
        if self.data.reported and self.share() > 0:
            span = round(-360 * 16 * self.share())
            painter.setPen(QPen(QColor(COLORS["accent"]), self.WIDTH, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            painter.drawArc(box, 90 * 16, span)
        painter.setPen(QColor(COLORS["text"] if self.data.reported else COLORS["muted"]))
        font = painter.font()
        font.setPixelSize(15 if self.data.reported else 12)
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self.word())

    def word(self):
        covered = self.data.covered
        if not self.data.reported:
            return "Soon"
        if covered is None:
            return "Thank" + chr(10) + "you"
        return f"{round(100 * covered)}%" + chr(10) + "covered"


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

        # The hero card: the promise, in the owner's words, and the art on the right.
        self.hero = SupportHero()
        hero = QVBoxLayout(self.hero)
        hero.setContentsMargins(32, 28, 32, 28)
        hero.setSpacing(8)
        eyebrow = label(EYEBROW.upper(), "eyebrow")
        eyebrow.setObjectName("eyebrow")
        hero.addWidget(eyebrow)
        self.heading = hinted(TITLE, WHY_FREE, "support-hero")
        hero.addWidget(self.heading)
        self.subtitle = label(HERO_TEXT, "page-subtitle", wrap=True)
        self.hero.text = self.subtitle
        hero.addWidget(self.subtitle)
        hero.addStretch(1)
        layout.addWidget(self.hero)
        layout.addSpacing(16 - layout.spacing())

        # Always in view: support so far (the ring) and the two places to give, then the ways that cost nothing.
        self.report_card, report = card(spacing=10, margins=(22, 18, 18, 18))
        report.addWidget(hinted(RING_TITLE, GIVE_LINE if data.reported else f"{GIVE_LINE} {RING_EMPTY}.", "row-heading"))
        ring_row = QHBoxLayout()
        ring_row.setSpacing(16)
        self.ring = Ring(data)
        ring_row.addWidget(self.ring, 0, Qt.AlignmentFlag.AlignVCenter)
        figures = QVBoxLayout()
        figures.setSpacing(2)
        figures.addStretch(1)
        if data.reported:
            self.received = label(data.money(data.received), "support-title")
            figures.addWidget(self.received)
            figures.addWidget(label("received", "small"))
            self.month = None
            if data.this_month is not None:
                figures.addSpacing(4)
                total = data.costs_total
                self.month = label(data.money(data.this_month), "row-heading")
                figures.addWidget(self.month)
                figures.addWidget(label(f"this month, of {data.money(total)}" if total else "this month", "small",
                                        wrap=True))
            if data.as_of:
                self.ring.setToolTip(plain_tip(f"As of {data.as_of}"))
        else:
            self.received = self.month = None
            ring_row.insertStretch(0, 1)   # nothing to say beside it yet: the ring stands in the middle
        figures.addStretch(1)
        ring_row.addLayout(figures, 1)
        report.addLayout(ring_row, 1)

        self.options = {}
        for index, (key, title, often, action) in enumerate(OPTIONS):
            url = SUPPORT_LINKS.get(key, "")
            if url:
                option = PictureChoice(title, "Heart" if index == 0 else "gift", f"support-{key}",
                                       lambda url=url: self.open_url(url), note=often, first=index == 0,
                                       height=TOP_HEIGHT, tip=f"Opens {url}. {MONEY_TEXT}")
                option.setAccessibleName(f"{action} in your browser")
                self.options[key] = option
        self.report_card.setMinimumHeight(TOP_HEIGHT)
        given = tuple(self.options.values())
        self.top = Tiles((self.report_card, *given), rows=(1 + len(given),), narrow=(1, max(1, len(given))))
        layout.addWidget(self.top)

        layout.addWidget(label(NOT_MONEY_TEXT, "panel-title"))
        self.tell = self.way("Tell a friend", "Share", self.copy_site_link, f"Copy {SITE_LINK} to send to a friend",
                             "Tell a friend: copy the sharever.app link")
        self.report = self.way("Report a problem", "bug", self.report_problem)
        self.discord = self.way(DISCORD_WORDS, "discord", self.copy_discord, f"Copy my Discord name ({DISCORD})",
                                f"Copy my Discord name, {DISCORD}")
        set_shown(self.discord, bool(DISCORD))
        self.star = self.way("Star on GitHub", "Star", lambda: self.open_url(SOURCE_URL), f"Opens {SOURCE_URL}",
                             "Star Sharever Connect on GitHub, in your browser")
        self.help_card = Tiles((self.tell, self.report, self.discord, self.star), rows=(4,), narrow=(2, 2))
        layout.addWidget(self.help_card)

        # The details, folded.
        folds = QVBoxLayout()
        folds.setSpacing(12)
        total = data.costs_total
        self.costs = FoldCard("file", "Where the money goes",
                              f"{data.money(total)} each month" if total is not None else "",
                              body_margins=(20, 0, 20, 20))
        bills = [tile(cost.name, COST_ICONS.get(cost.name, "file"), cost.name, data.money(cost.monthly) or "",
                      hint=cost.what) for cost in data.costs]
        for bill, cost in zip(bills, data.costs):
            bill.setToolTip(plain_tip(cost.what))
        if total is not None:
            bills.append(tile("Total each month", "Heart", data.money(total), "each month"))
        self.bills = EvenTiles(bills, least=250, most=3, gap=12)
        self.bills.setContentsMargins(0, 16, 0, 0)
        self.costs.add(self.bills)
        self.supporters = FoldCard("users", "Supporters",
                                   f"{len(data.supporters)} name{'' if len(data.supporters) == 1 else 's'}"
                                   if data.supporters else "", body_margins=(20, 0, 20, 20))
        self.names = label(" · ".join(data.supporters) or SUPPORTERS_EMPTY, "body", wrap=True)
        self.names.setContentsMargins(0, 16, 0, 0)
        self.supporters.add(self.names)
        self.folds = (self.costs, self.supporters)
        for fold in self.folds:
            folds.addWidget(fold)
        layout.addLayout(folds)
        self.cards = (self.report_card, *self.options.values(), self.help_card) + self.folds

        layout.addSpacing(12 - layout.spacing())
        self.thanks = label(THANKS, "muted", wrap=True)
        self.thanks.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.thanks)
        # The page's spare height goes here only: shared with the cards above (stretch 0 everywhere), it made them
        # shrink as a fold below opened, and the fold you clicked slid 80 px up under the pointer (build14).
        layout.addStretch(1)

    def way(self, words, glyph, run, tip="", name=""):
        """One way to help that costs nothing, as a tile."""
        choice = PictureChoice(words, glyph, None, run, height=108, tip=tip)
        choice.setAccessibleName(name or words)
        return choice

    def copy_discord(self):
        QGuiApplication.clipboard().setText(DISCORD)
        self.discord.setText("Copied")
        QTimer.singleShot(2400, self.discord, lambda: self.discord.setText(DISCORD_WORDS))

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
