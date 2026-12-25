"""My game's switches that are pictures: each shows what it does. On, the picture is lit and has it; off, it is grey and
hasn't. The pictures are Sharever's own map art with the effect drawn over it."""

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import map_art
from ..components import COLORS, Toggle, hinted, icon_pixmap
from ..map_tiles import _Picture
from ..painting import ends_painters
from .settings_editor import set_toggle
from .settings_tiles import rounded

TALL, WIDE_TALL = 96, 112     # the picture's height in a tile and in the wide one
NAME_TALL = 60                # room under the picture for a name of two lines
RADIUS = 12
KEPT = 80
_variants = {}


# The pictures ----------------------------------------------------------------------------------------------------------
@ends_painters
def changed(image, kind):
    """``image`` as ``kind`` has it: "grey", "blurred" or "moving". Made once per picture."""
    key = image.cacheKey(), kind
    if key not in _variants:
        while len(_variants) >= KEPT:
            del _variants[next(iter(_variants))]
        plain = QImage(image)
        plain.setDevicePixelRatio(1.0)
        size, smooth = plain.size(), Qt.TransformationMode.SmoothTransformation
        if kind == "grey":
            made = plain.convertToFormat(QImage.Format.Format_Grayscale8).convertToFormat(QImage.Format.Format_RGB32)
        elif kind == "blurred":
            small = plain.scaledToWidth(max(1, size.width() // 14), smooth)
            made = small.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
        else:
            made = QImage(plain.convertToFormat(QImage.Format.Format_RGB32))
            painter = QPainter(made)
            for step in range(1, 10):   # the same picture again and again, each a little to the side
                painter.setOpacity(1 / (step + 1))
                painter.drawImage(QPointF(step * size.width() / 90, 0), plain)
            painter.end()
        made.setDevicePixelRatio(image.devicePixelRatio())
        _variants[key] = made
    return _variants[key]


def words_font(size, weight=QFont.Weight.DemiBold):
    font = QFont(COLORS.get("font", "Segoe UI"))
    font.setPixelSize(size)
    font.setWeight(weight)
    return font


def chip(painter, words, left, top, colour="#FFFFFF", size=11):
    """Words on a small dark plate, as the game shows them."""
    painter.setFont(words_font(size))
    wide = painter.fontMetrics().horizontalAdvance(words) + 14
    plate = QRectF(left, top, wide, size + 9)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(8, 5, 6, 190))
    painter.drawRoundedRect(plate, 5, 5)
    painter.setPen(QColor(colour))
    painter.drawText(plate, Qt.AlignmentFlag.AlignCenter, words)
    return plate


def lines(painter, pairs, colour, wide=2.0):
    """Short lines with a dark edge, so they show on any picture."""
    for pen in (QPen(QColor(0, 0, 0, 150), wide + 2), QPen(QColor(colour), wide)):
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        for one, other in pairs:
            painter.drawLine(QPointF(*one), QPointF(*other))


def crosshair(painter, box, _on):
    x, y = box.center().x(), box.center().y()
    lines(painter, [((x + a * 5, y + b * 5), (x + a * 13, y + b * 13)) for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1))],
          "#FFFFFF")


def hit(painter, box, _on):
    x, y = box.center().x(), box.center().y()
    lines(painter, [((x + a * 5, y + b * 5), (x + a * 12, y + b * 12)) for a in (1, -1) for b in (1, -1)], "#FFFFFF", 2.6)


def names(painter, box, _on):
    chip(painter, "Rex · Lvl 150", box.left() + box.width() * 0.2, box.top() + 12)


def colours(painter, box, on):
    """Three item names; without the option they are all white."""
    for line, (words, colour) in enumerate((("Ascendant", "#4FE3F2"), ("Journeyman", "#C08BFF"), ("Ramshackle", "#6EE07A"))):
        chip(painter, words, box.left() + 12, box.top() + 11 + line * 25, colour if on else "#D8D2D4")


def blood(painter, box, _on):
    painter.setPen(Qt.PenStyle.NoPen)
    for colour, grow in ((QColor(30, 0, 3, 170), 2.0), (QColor("#D90F1E"), 0.0)):
        painter.setBrush(colour)
        for x, y, size in ((.30, .42, 15), (.38, .60, 9), (.21, .62, 7), (.42, .30, 5), (.17, .32, 4), (.47, .52, 3.5),
                           (.31, .82, 4.5), (.52, .70, 2.5), (.12, .50, 2.5)):
            painter.drawEllipse(QPointF(box.left() + x * box.width(), box.top() + y * box.height()), size + grow,
                                size * 0.86 + grow)


def riding(painter, box, _on):
    """The back of the head of what you ride, right before you."""
    middle, foot = box.center().x(), box.bottom()
    painter.setPen(QPen(QColor(255, 120, 125, 90), 1.5))
    painter.setBrush(QColor("#0B0506"))
    for side in (-1, 1):
        painter.drawPolygon([QPointF(middle + side * 14, foot - 40), QPointF(middle + side * 38, foot - 66),
                             QPointF(middle + side * 34, foot - 28)])
    painter.drawEllipse(QPointF(middle, foot + 2), 46, 50)
    lines(painter, [((middle - 10, foot - 22), (middle - 58, foot + 4)), ((middle + 10, foot - 22), (middle + 58, foot + 4))],
          "#8A5A3C", 3)


def joined(painter, box, _on):
    chip(painter, "Anna joined", box.left() + 12, box.bottom() - 34)


def degrees(painter, box, on):
    chip(painter, "75 °F" if on else "24 °C", box.left() + 12, box.bottom() - 40, size=16)


def bars(glyph):
    """A sound: its picture and how loud it is over a moment; without it, silence."""
    heights = (.25, .5, .85, .45, .7, 1, .6, .35, .8, .5, .3)

    def paint(painter, box, on):
        size, left, middle = 26, box.left() + 16, box.center().y()
        painter.drawPixmap(QPointF(left, middle - size / 2), icon_pixmap(glyph, "#FFFFFF" if on else "#B9B1B4", size))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#FFFFFF" if on else "#8D8588"))
        start = left + size + 14
        for index, height in enumerate(heights):
            x = start + index * 7
            if x > box.right() - 12:
                break
            tall = 34 * height if on else 3
            painter.drawRoundedRect(QRectF(x, middle - tall / 2, 3, tall), 1.5, 1.5)
    return paint


# {option: (its drawing, assets/scenes/game-….jpg; while there is none: the map whose art it stands on, what is done to
# that, what is drawn over it, whether that is there when off)}
PICTURES = {
    "bPreventCrosshair": ("crosshair", "ragnarok", None, crosshair, False),
    "bPreventHitMarkers": ("hit", "valguero", None, hit, False),
    "bFloatingNames": ("names", "island", None, names, False),
    "bPreventColorizedItemNames": ("colours", "center", None, colours, True),
    "bNoBloodEffects": ("blood", "scorched-earth", None, blood, False),
    "bDisableTorporEffect": ("knocked-out", "ark", "blurred", None, False),
    "bMotionBlur": ("motion-blur", "crystal-isles", "moving", None, False),
    "bFirstPersonRiding": ("riding", "fjordur", None, riding, False),
    "bJoinNotifications": ("joined", "lost-island", None, joined, False),
    "bTemperatureF": ("degrees", "genesis", None, degrees, True),
    "DisableMenuMusic": ("music", "aberration", None, bars("music"), True),
    "bPreventInventoryOpeningSounds": ("inventory", "extinction", None, bars("bag"), True),
    "bPreventItemCraftingSounds": ("crafting", "genesis-2", None, bars("hammer"), True),
    "bToggleToTalk": ("talk", "ragnarok", None, bars("mic"), True),
    "smooth": ("smooth", "valguero", None, None, False),
}


class PictureSwitch(QWidget):
    """One option as a picture with its switch on it and its name under it. A press anywhere turns it. ``whole`` rows are
    a wide picture with the name on it."""

    moved = Signal(object)

    def __init__(self, row):
        super().__init__()
        self.row, self.value = row, None
        name, art, self.change, self.effect, self.always = PICTURES[row.id]
        self.picture = _Picture(self, *map_art.scene(f"game-{name}", art))
        self.setProperty("whole", row.whole)
        self.setMinimumWidth(1)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAccessibleName(row.label)
        self.toggle = Toggle(row.label)
        self.toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.toggle.toggled.connect(self.take)
        self.name = hinted(row.label, row.why, "row-heading" if row.whole else "row-title")
        self._pressed = self.editable = False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        if row.whole:
            self.setMinimumHeight(WIDE_TALL)
            line = QHBoxLayout()
            line.setContentsMargins(20, 0, 20, 0)
            line.addWidget(self.name, 1, Qt.AlignmentFlag.AlignVCenter)
            line.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignVCenter)
            column.addLayout(line)
        else:
            top = QHBoxLayout()
            top.setContentsMargins(10, 10, 10, 0)
            top.addStretch(1)
            top.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignTop)
            holder = QWidget()
            holder.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
            holder.setLayout(top)
            holder.setFixedHeight(TALL)
            column.addWidget(holder)
            self.setFixedHeight(TALL + NAME_TALL)
            under = QHBoxLayout()
            under.setContentsMargins(12, 9, 10, 11)
            under.addWidget(self.name, 1, Qt.AlignmentFlag.AlignTop)
            column.addLayout(under, 1)

    # What a page of tiles asks of each (settings_board's tiles have the same)
    def show_values(self, values):
        value, _together = self.row.read(values)
        if value != self.value:
            self.value = value
            self.update()
        set_toggle(self.toggle, value)

    def take(self, on):
        self.moved.emit(self.row.write(on))

    def set_editable(self, on):
        self.editable = on
        self.toggle.setEnabled(on)
        self.setCursor(Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.ArrowCursor)
        self.update()

    def mousePressEvent(self, event):   # noqa: N802
        self._pressed = event.button() == Qt.MouseButton.LeftButton and self.editable
        event.accept()

    def mouseReleaseEvent(self, event):   # noqa: N802
        pressed, self._pressed = self._pressed, False
        event.accept()
        if pressed and self.rect().contains(event.position().toPoint()):
            self.toggle.toggle()

    def art_image(self, box):
        image = self.picture.get(round(box.width()), round(box.height()))
        if image is None:
            return None
        if not self.value:
            return changed(image, "grey")
        return changed(image, self.change) if self.change else image

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        from ..theme import blit
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        whole = QRectF(self.rect())
        shape = rounded(whole.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS)
        on, wide = bool(self.value), self.row.whole
        painter.setClipPath(shape)
        painter.fillRect(whole, QColor(COLORS["elevated"]))
        if on and not wide:
            painter.fillRect(whole, QColor(229, 32, 46, 20))
        box = whole if wide else QRectF(0, 0, whole.width(), TALL)
        map_art.placeholder(painter, box)
        image = self.art_image(box)
        if image is not None:
            painter.setOpacity(self.picture.level * (1.0 if on else 0.5))
            blit(painter, image, 0, 0)
            painter.setOpacity(1.0)
        if self.effect is not None and (on or self.always):
            self.effect(painter, box, on)
        if wide:   # a shade from the left, for the name
            side = QLinearGradient(0, 0, whole.width() * 0.75, 0)
            side.setColorAt(0, QColor(10, 7, 8, 215))
            side.setColorAt(1, QColor(10, 7, 8, 0))
            painter.fillRect(whole, side)
        plate = QRectF(self.toggle.mapTo(self, QPoint(0, 0)), self.toggle.size()).adjusted(-3, -3, 3, 3)
        painter.setPen(Qt.PenStyle.NoPen)   # the red switch on red art needs a ground of its own
        painter.setBrush(QColor(8, 5, 6, 200))
        painter.drawRoundedRect(plate, plate.height() / 2, plate.height() / 2)
        painter.setClipping(False)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        lit = self.editable and self.underMouse()
        painter.setPen(QPen(QColor(229, 32, 46, 190 if lit else 130) if on else QColor(255, 255, 255, 60 if lit else 26), 1))
        painter.drawPath(shape)
