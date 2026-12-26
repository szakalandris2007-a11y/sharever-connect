"""What every Mods screen is made of (0.5.7): the card with a large square picture.

A mod and a list look the same everywhere: the picture (a press adds; a red plus comes with the pointer), the name, who
made it, two facts and Details. The picture is one widget that paints itself, so a page of 24 cards stays light; one
that hasn't come yet is a quiet tile exactly as large, so nothing moves when it arrives.
"""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QFontMetricsF, QLinearGradient, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..components import OneLine, icon_pixmap, motion_ms
from ..painting import ends_painters
from ..theme import SoftButton, Tween, color, font, mix
from .mods_parts import PICTURE_FADE

GAP = 16                     # between cards
EMPTY = "#1B181A"            # behind a picture that isn't there (yet)
TAG_TONES = {"warning": "#FBBF24", "success": "#4ADE80", "error": "#F87171", "accent": "#F0444F"}


@ends_painters
def rounded(pixmap, width, height, radius, ratio, square_foot=False):
    """``pixmap`` scaled to cover ``width`` x ``height``, its corners cut (``square_foot``: only the upper two). In one
    pass, as a brush: the first turn of a full page draws eight of these."""
    wide, high = max(1, round(width * ratio)), max(1, round(height * ratio))
    made = QPixmap(wide, high)
    made.fill(Qt.GlobalColor.transparent)
    scale = max(wide / pixmap.width(), high / pixmap.height())
    place = QTransform.fromTranslate((wide - pixmap.width() * scale) / 2, (high - pixmap.height() * scale) / 2)
    place.scale(scale, scale)
    source = QPixmap(pixmap)
    source.setDevicePixelRatio(1.0)
    brush = QBrush(source)
    brush.setTransform(place)
    painter = QPainter(made)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(brush)
    painter.drawRoundedRect(QRectF(0, 0, wide, high + (radius * ratio if square_foot else 0)), radius * ratio,
                            radius * ratio)
    painter.end()
    made.setDevicePixelRatio(ratio)
    return made


def paint_tag(painter, widget, words, tone="", top=False, check=False, left=False):
    """One short dark tag on a picture: at its foot on the left, or (``top``) in its upper right corner (``left``: the
    upper left). ``check``: a small tick before the words."""
    face = font("small", widget.font())
    painter.setFont(face)
    metrics = QFontMetricsF(face)
    before = 13 if tone in TAG_TONES else 17 if check else 0
    height = metrics.height() + 8
    words = metrics.elidedText(words, Qt.TextElideMode.ElideRight, widget.width() - 40 - before)
    width = metrics.horizontalAdvance(words) + 20 + before
    area = QRectF(widget.width() - 10 - width if top and not left else 10, 10 if top else widget.height() - 10 - height, width, height)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(9, 9, 11, 224))
    painter.drawRoundedRect(area, height / 2, height / 2)
    if tone in TAG_TONES:
        painter.setBrush(QColor(TAG_TONES[tone]))
        painter.drawEllipse(QPointF(area.x() + 13, area.center().y()), 3, 3)
    elif check:
        painter.setPen(QPen(QColor("#F5F5F7"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        x, y = area.x() + 15, area.center().y()
        painter.drawPolyline([QPointF(x - 4, y), QPointF(x - 1.2, y + 3), QPointF(x + 4.6, y - 3.4)])
    painter.setPen(QColor("#F5F5F7"))
    painter.drawText(area.adjusted(10 + before, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, words)


def paint_red(painter, area, radius, glyph, size, clear=0.0):
    """Sharever's own red mod picture: what a list shows, as it has none of its own. ``clear``: how far its sign has
    faded, for the plus that comes in its place."""
    fill = QLinearGradient(area.topLeft(), area.bottomRight())
    fill.setColorAt(0, QColor("#D8242F"))
    fill.setColorAt(1, QColor("#7C0F18"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawRoundedRect(area, radius, radius)
    painter.setOpacity(painter.opacity() * (1.0 - clear))
    painter.drawPixmap(round(area.center().x() - size / 2), round(area.center().y() - size / 2),
                       icon_pixmap(glyph, "#FFFFFF", size))


class CardPicture(QAbstractButton):
    """The large square on top of a card, and the button that adds it: the pointer over it brings a red plus, one
    press adds. ``set_done``: it is added, said in its corner. ``text()`` is its action's words for screen readers."""

    RADIUS = 13
    CIRCLE = 58

    def __init__(self, red=None):
        super().__init__()
        self.red = red            # the glyph of Sharever's red picture, for what has no picture of its own
        self.source = None        # the picture as it came
        self.wanted = None        # a list's own by its SHA-256, while it is on its way (list_pictures.py)
        self.made = None          # (width, height, ratio, that picture cut to this size)
        self.tag = None           # (words, tone) at its foot
        self.done = ""            # its corner's words once it is added
        self.offers = True        # the plus comes with the pointer
        self.number = 0           # its place in a list, in the upper left corner
        self.dim = False          # a mod that is off
        self.ring = False         # lit for a moment
        self.shown = Tween(self, 1.0, motion_ms(PICTURE_FADE))
        self.shown.changed.connect(self.update)
        self.lit = Tween(self, 0.0, "press")
        self.lit.changed.connect(self.update)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self):   # noqa: N802
        return QSize(208, self.height())

    @property
    def has_picture(self):
        return self.source is not None

    def set_picture(self, pixmap, fade=False):
        self.source, self.made = pixmap, None
        if fade and motion_ms(PICTURE_FADE):
            self.shown.to(0.0, animate=False)
            self.shown.to(1.0)
        self.update()

    def set_tag(self, tag):
        self.tag = tag
        self.update()

    def set_done(self, words, offers=True):
        """``words`` in its corner ("" for none); ``offers``: a press still adds, so the plus still comes."""
        self.done, self.offers = words, offers
        self.update()

    def set_number(self, number):
        if number != self.number:
            self.number = number
            self.update()

    def set_dim(self, on):
        if on != self.dim:
            self.dim = on
            self.update()

    def set_ring(self, on):
        self.ring = bool(on)
        self.update()

    def enterEvent(self, event):   # noqa: N802
        super().enterEvent(event)
        self.lit.to(1.0)

    def leaveEvent(self, event):   # noqa: N802
        super().leaveEvent(event)
        self.lit.to(0.0)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height, ratio = self.width(), self.height(), self.devicePixelRatioF()
        whole = QRectF(0, 0, width, height + self.RADIUS)   # only its upper corners are round
        alpha = self.shown.value if self.source is not None else 0.0
        if alpha < 1.0:
            if self.red:
                paint_red(painter, whole, self.RADIUS, self.red, max(48, round(width * 0.3)),
                          self.lit.value if self.offers else 0.0)
                painter.setOpacity(1.0)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(EMPTY))
                painter.drawRoundedRect(whole, self.RADIUS, self.RADIUS)
                painter.setOpacity(0.7)
                painter.drawPixmap(round((width - 28) / 2), round((height - 28) / 2),
                                   icon_pixmap("Puzzle", "accentHighlight", 28))
                painter.setOpacity(1.0)
        if self.source is not None:
            if self.made is None or self.made[:3] != (width, height, ratio):
                self.made = (width, height, ratio, rounded(self.source, width, height, self.RADIUS, ratio, True))
            painter.setOpacity(alpha)
            painter.drawPixmap(0, 0, self.made[3])
            painter.setOpacity(1.0)
        if self.dim:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(12, 10, 11, 165))
            painter.drawRoundedRect(whole, self.RADIUS, self.RADIUS)
        if self.offers and self.lit.value > 0:
            self.paint_plus(painter, whole)
        if self.tag:
            paint_tag(painter, self, *self.tag)
        if self.number:
            paint_tag(painter, self, str(self.number), top=True, left=True)
        if self.done:
            paint_tag(painter, self, self.done, top=True, check=True)
        if self.ring:
            painter.setPen(QPen(QColor(TAG_TONES["accent"]), 4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(2, 2, width - 4, height - 4), self.RADIUS - 2, self.RADIUS - 2)
        painter.end()

    def paint_plus(self, painter, whole):
        painter.setOpacity(self.lit.value)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(8, 6, 7, 120))
        painter.drawRoundedRect(whole, self.RADIUS, self.RADIUS)
        middle, half = QPointF(self.width() / 2, self.height() / 2), self.CIRCLE / 2
        painter.setBrush(QColor("#A8141F") if self.isDown() else QColor("#D21F2B"))
        painter.drawEllipse(middle, half, half)
        painter.setPen(QPen(QColor("#FFFFFF"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        arm = half * 0.42
        painter.drawLine(middle - QPointF(arm, 0), middle + QPointF(arm, 0))
        painter.drawLine(middle - QPointF(0, arm), middle + QPointF(0, arm))
        painter.setOpacity(1.0)


class RedTile(QWidget):
    """The same red picture, small, at the start of a list's row."""

    def __init__(self, glyph, side=48):
        super().__init__()
        self.glyph = glyph
        self.source, self.made = None, None   # the list's own picture, and that cut to this size
        self.wanted = None        # its SHA-256, while it is on its way (list_pictures.py)
        self.shown = Tween(self, 1.0, motion_ms(PICTURE_FADE))
        self.shown.changed.connect(self.update)
        self.setFixedSize(side, side)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_glyph(self, glyph):
        if glyph != self.glyph:
            self.glyph = glyph
            self.update()

    def set_picture(self, pixmap, fade=False):
        """The list's own picture, or None for the red one."""
        self.source, self.made = pixmap, None
        self.shown.to(0.0 if fade and motion_ms(PICTURE_FADE) else 1.0, animate=False)
        self.shown.to(1.0)
        self.update()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        radius, ratio = 11 if self.width() < 80 else 18, self.devicePixelRatioF()
        if self.source is None or self.shown.value < 1.0:
            paint_red(painter, QRectF(self.rect()), radius, self.glyph, round(self.width() * 0.46))
        if self.source is not None:
            if self.made is None or self.made[0] != ratio:
                self.made = (ratio, rounded(self.source, self.width(), self.height(), radius, ratio))
            painter.setOpacity(self.shown.value)
            painter.drawPixmap(0, 0, self.made[1])
            painter.setOpacity(1.0)
        self.paint_over(painter)
        painter.end()

    def paint_over(self, painter):
        """What a page's own tile shows on top."""


class PressCard(QFrame):
    """A card that is pressed as a whole: its own quiet hover, painted here (no style sheet is read again)."""

    RADIUS = 14

    def __init__(self):
        super().__init__()
        self.lit = Tween(self, 0.0, "press")
        self.lit.changed.connect(self.update)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event):   # noqa: N802
        super().enterEvent(event)
        self.lit.to(1.0)

    def leaveEvent(self, event):   # noqa: N802
        super().leaveEvent(event)
        self.lit.to(0.0)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(mix(color("rgba(255,255,255,0.08)"), color("rgba(255,255,255,0.22)"), self.lit.value), 1))
        painter.setBrush(mix(QColor("#151314"), QColor("#1D1A1C"), self.lit.value))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.RADIUS, self.RADIUS)
        painter.end()


class Capsule(SoftButton):
    """The one small round button on a card: "Add", or "Added" once it is done (still pressed, for one more place)."""

    STYLES = {**SoftButton.STYLES, "glass": (15, 14, 6, "button")}

    def __init__(self, words, action, done=False, icon_name=None):
        super().__init__(words, "glass", icon_name)
        self.done = done
        self.setFixedHeight(30)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clicked.connect(lambda _checked=False: action())

    def set_done(self, words, done, icon_name=None):
        self.setText(words)
        self.done, self.icon_name = done, icon_name
        self.updateGeometry()
        self.update()

    def colours(self):
        if self.done:
            clear = color("rgba(255,255,255,0.03)")
            return clear, color("rgba(255,255,255,0.09)"), clear, None, None, color("muted")
        return (color("rgba(255,255,255,0.11)"), color("accentDark"), mix(color("accentDark"), "#A8141F", 1.0), None,
                None, QColor("#FFFFFF"))


class PictureCard(PressCard):
    """A mod, or a list, as one card: its square picture (pressed: added), its name, two lines of facts and Details,
    which a press anywhere under the picture opens too. Every grid of cards in Mods is made of these."""

    WIDTH = 208   # never narrower: the grid then has fewer columns

    def __init__(self, title, by, line, details, red=None):
        super().__init__()
        self.details = details
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        column = QVBoxLayout(self)
        column.setContentsMargins(1, 1, 1, 12)
        column.setSpacing(10)
        self.picture = self.button = CardPicture(red)
        self.picture.setFixedHeight(self.WIDTH)
        column.addWidget(self.picture)
        words = QVBoxLayout()
        words.setContentsMargins(13, 0, 12, 0)
        words.setSpacing(1)
        self.title = OneLine(title, "row-title")
        self.by = OneLine(by or " ", "small")   # its line is there either way
        self.line = OneLine(line, "small")
        for one in (self.title, self.by, self.line):
            one.setProperty("elides", True)
        words.addWidget(self.title)
        words.addWidget(self.by)
        self.foot = QHBoxLayout()
        self.foot.setContentsMargins(0, 7, 0, 0)
        self.foot.setSpacing(8)
        self.foot.addWidget(self.line, 1)
        self.more = Capsule("Details", lambda: self.details())
        self.more.setAccessibleName(f"Details: {title}")
        self.foot.addWidget(self.more, 0, Qt.AlignmentFlag.AlignVCenter)
        words.addLayout(self.foot)
        column.addLayout(words)
        self.setAccessibleName(", ".join(part for part in (title, by, line) if part))

    def minimumSizeHint(self):   # noqa: N802
        return QSize(self.WIDTH, super().minimumSizeHint().height())

    def set_side(self, side):
        """The picture is a square as wide as the card: said by the grid, before the card is laid out."""
        if self.picture.height() != side:
            self.picture.setFixedHeight(side)

    def mousePressEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.details()
            return
        super().mousePressEvent(event)


def columns_for(width, most=6):
    """How many cards a grid this wide holds beside each other: as many as fit at their least width, so a card is
    about the same size in every window. (Without five, a maximised window had four cards 283 px wide where a
    smaller window had them at 230: the owner's friend, 25 Dec, "a bit big".)"""
    return next((count for count in (6, 5, 4, 3, 2) if count <= most and
                 (width + GAP) // (PictureCard.WIDTH + GAP) >= count), 1)


def side_for(width, columns):
    """The side of a card's picture there: as wide as the card is, less its two hairlines."""
    return max(120, (width - (columns - 1) * GAP) // columns - 2)


__all__ = ["GAP", "Capsule", "CardPicture", "PictureCard", "PressCard", "RedTile", "columns_for", "rounded", "side_for"]
