"""Mossort's design system, in Sharever's colours (the redesign plan, Mossort 0.1.57).

One "season": the colours, type, shapes and motion from DESIGN_TOKENS.json (its "season" section), and the
pieces every control builds on:

* ``soft_ease`` and ``close_ease``: Mossort's two curves, exactly (cubic-bezier 0.25,0.1,0.25,1 and
  0.4,0,0.9,0.6).
* ``Tween``: one animated number that is retargeted from where it is now, never restarted.
* ``SoftButton``: a button that fades its own colours on hover and press (220 ms; a style sheet's :hover can
  only switch them). Disabled draws at 45 % opacity.
* ``GlassCard``: the translucent card with its crimson hairline.
* ``glyph``: icons from Windows' own icon font (Segoe Fluent Icons, Segoe MDL2 Assets on Windows 10).

With Windows' "Animation effects" off (or Connect's own reduced motion) every Tween lands at once.
"""

import json
import os
import time

import shiboken6
from pathlib import Path

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QIcon, QImage, QPainter, QPen, QPixmap, QRegion
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QSizePolicy, QStyle, QStyleOptionComboBox, QStylePainter,
                               QToolTip, QVBoxLayout, QWidget)

from .painting import ends_painters
from .plain_buttons import QPushButton

ASSETS = Path(__file__).with_name("assets")
TOKENS = json.loads((ASSETS / "DESIGN_TOKENS.json").read_text(encoding="utf-8"))
SEASON = TOKENS["season"]
TYPE = SEASON["type"]
SHAPE = SEASON["shape"]
LAYOUT = SEASON["layout"]
MS = {key: value for key, value in SEASON["motion"].items() if key not in ("pageSlide", "disabledOpacity")}
PAGE_SLIDE = SEASON["motion"]["pageSlide"]
DISABLED_OPACITY = SEASON["motion"]["disabledOpacity"]


def color(value):
    """A season colour ("#RRGGBB" or "rgba(r,g,b,a)", a = 0..1) as a QColor."""
    if isinstance(value, QColor):
        return QColor(value)
    value = SEASON.get(value, value)
    if value.startswith("rgba("):
        r, g, b, a = (part.strip() for part in value[5:-1].split(","))
        result = QColor(int(r), int(g), int(b))
        result.setAlphaF(float(a))
        return result
    return QColor(value)


def mix(a, b, t):
    """The colour ``t`` of the way from ``a`` to ``b`` (alpha included)."""
    a, b = color(a), color(b)
    t = max(0.0, min(1.0, t))
    return QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * t, a.greenF() + (b.greenF() - a.greenF()) * t,
                           a.blueF() + (b.blueF() - a.blueF()) * t, a.alphaF() + (b.alphaF() - a.alphaF()) * t)


# Curves and timing -------------------------------------------------------------------------------
def _bezier(points):
    x1, y1, x2, y2 = points
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1.0, 1.0))
    return curve


def soft_ease():
    """Mossort's SoftEase: cubic-bezier(0.25, 0.1, 0.25, 1), for everything that arrives or moves."""
    return _bezier(SEASON["curves"]["soft"])


def in_out_ease():
    """Ease-in-out, cubic-bezier(0.42, 0, 0.58, 1): sections folding open and shut, both ways."""
    return _bezier(SEASON["curves"]["inOut"])


def close_ease():
    """Mossort's closing curve: cubic-bezier(0.4, 0, 0.9, 0.6), for menus folding away (it speeds up)."""
    return _bezier(SEASON["curves"]["close"])


def reduces_motion():
    from .components import reduces_motion as reduced
    return reduced()


def duration(name):
    """The ``name`` duration in ms (or ``name`` itself when it is a number of ms), or 0 when motion is reduced
    (Windows' setting or Connect's own)."""
    return 0 if reduces_motion() else (int(name) if isinstance(name, (int, float)) else MS[name])


_noise = None
NOISE_SIZE = 128


def noise_tile():
    """A fixed tile of triangular noise, about one 8-bit level either way (0 to 2 levels, in 16-bit steps)."""
    global _noise
    if _noise is None:
        import random
        from PySide6.QtGui import QImage
        source = random.Random(20261214).randbytes(NOISE_SIZE * NOISE_SIZE * 6)
        data = bytearray()
        opaque = (65535).to_bytes(2, "little")
        for i in range(0, len(source), 6):
            for channel in range(i, i + 6, 2):   # each channel its own noise: no run of one colour survives
                value = ((source[channel] + source[channel + 1]) * 257 + 127) // 255   # 0 .. 514: two levels
                data += value.to_bytes(2, "little")
            data += opaque
        _noise = QImage(bytes(data), NOISE_SIZE, NOISE_SIZE, NOISE_SIZE * 8, QImage.Format.Format_RGBX64).copy()
    return _noise


def dither(painter, rect, clip=None):
    """Turn what ``painter`` drew at 16 bits a channel (a Format_RGBA64 / RGBX64 image) into what rounds to 8 bits
    without bands: one level off every channel (Difference with one level, exact for anything at least one level
    bright), then about one level of triangular noise back on (0 to 2 levels, one on average). ``rect`` in the
    image's device pixels; ``clip`` an optional QPainterPath (device pixels) the noise stays inside."""
    painter.save()
    painter.resetTransform()
    if clip is not None:
        painter.setClipPath(clip)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Difference)
    painter.fillRect(rect, QColor.fromRgba64(257, 257, 257, 65535))
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    tile = noise_tile()
    left, top = int(rect.left()), int(rect.top())
    for y in range(top, top + int(rect.height()) + 1, NOISE_SIZE):
        for x in range(left, left + int(rect.width()) + 1, NOISE_SIZE):
            painter.drawImage(x, y, tile)   # drawImage keeps 16 bits; a texture brush is cut to 8 first
    painter.restore()


@ends_painters
def dithered_gradient(width, height, start, end, stops):
    """An opaque 8-bit picture (``width`` x ``height`` device pixels) of a linear gradient from ``start`` to
    ``end`` (QPointF, device pixels) through ``stops`` ((at, colour) pairs), without bands: painted at 16 bits a
    channel and dithered (see dither). A plain QLinearGradient on a dark card steps one level every 90 px or so
    and shows stripes. About 12 ms at 3840 x 2160, once per size."""
    from PySide6.QtGui import QImage, QLinearGradient
    image = QImage(max(1, width), max(1, height), QImage.Format.Format_RGBX64)
    painter = QPainter(image)
    gradient = QLinearGradient(start, end)
    for at, value in stops:
        gradient.setColorAt(at, QColor(value))
    painter.fillRect(image.rect(), gradient)
    dither(painter, image.rect())
    painter.end()
    return image.convertToFormat(QImage.Format.Format_RGB32)


def blit(painter, pixmap, x=0, y=0):
    """Draw ``pixmap`` (made at the painter's own pixel ratio) 1:1 in device pixels, at ``x``, ``y`` in logical
    pixels. Drawn through the painter's scale at a scaled display (150 %), Qt takes its scaling path even when
    nothing needs scaling: about three times slower (a 4K window: 15 ms instead of 5)."""
    ratio = pixmap.devicePixelRatio()
    painter.save()
    if ratio != 1.0:
        painter.scale(1 / ratio, 1 / ratio)
        pixmap.setDevicePixelRatio(1.0)
    try:
        # A widget at an odd position on a 150 % screen starts half-way into a device pixel: move to the
        # nearest whole one, so the picture lands 1:1 on the screen's pixels and is never resampled.
        at = snap(painter, QPointF(round(x * ratio), round(y * ratio)))
        if isinstance(pixmap, QImage):
            painter.drawImage(at, pixmap)
        else:
            painter.drawPixmap(at, pixmap)
    finally:
        pixmap.setDevicePixelRatio(ratio)
        painter.restore()


def snap(painter, point):
    """``point`` (in the painter's current units, which must be device pixels) moved so that it falls on a whole
    device pixel."""
    device = painter.deviceTransform().map(point)
    return QPointF(point.x() + round(device.x()) - device.x(), point.y() + round(device.y()) - device.y())


from .frame_clock import ClockAnimation, FrameClock  # noqa: E402  (ticks at the display's refresh rate)


class Tween(QObject):
    """One animated number. ``to()`` heads for a new value from wherever it is now (a hover that ends half-way
    turns around there); ``changed`` carries every step."""

    changed = Signal(float)
    finished = Signal()

    def __init__(self, parent, value=0.0, name="press", curve=soft_ease, big=False):
        super().__init__(parent)
        self.big = big   # a big-area motion (a page fade, a scroll): the clock's reduced cadence
        self.value = float(value)
        self.target = float(value)
        self.name = name
        self.curve = curve
        self.animation = None

    @property
    def running(self):
        return self.animation is not None and self.animation.state() == QVariantAnimation.State.Running

    def to(self, target, animate=True, name=None, curve=None):
        target = float(target)
        if target == self.target and (self.running or self.value == target):
            return
        self.target = target
        self.stop()
        ms = duration(name or self.name) if animate else 0
        if ms <= 0 or self.value == target:
            self._set(target)
            self.finished.emit()
            return
        animation = ClockAnimation(self, big=self.big)
        animation.setStartValue(self.value)
        animation.setEndValue(target)
        animation.setDuration(ms)
        animation.setEasingCurve((curve or self.curve)())
        animation.valueChanged.connect(lambda value: self._set(float(value)))
        animation.finished.connect(lambda: self._done(animation))
        self.animation = animation
        animation.start()

    def stop(self):
        if self.animation is not None:
            old, self.animation = self.animation, None
            old.stop()
            old.deleteLater()

    def finish(self):
        """Land at the target now (tests, or a widget being torn down)."""
        if self.running:
            self.stop()
            self._set(self.target)
            self.finished.emit()

    def _set(self, value):
        self.value = value
        self.changed.emit(value)

    def _done(self, animation):
        if animation is self.animation:
            self.animation = None
            self._set(self.target)
            self.finished.emit()


# Type and icons ----------------------------------------------------------------------------------
def font(role, base=None):
    """A QFont of the type ramp's ``role`` (sizes in logical pixels)."""
    size, weight = TYPE[role]
    result = QFont(base) if base is not None else QFont(QApplication.font())
    result.setPixelSize(size)
    result.setWeight(QFont.Weight(weight))
    if role == "wordmark":
        result.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 98)   # Mossort's CharacterSpacing -20
    elif role == "eyebrow":
        result.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, size * 0.15)   # CharacterSpacing 150
    return result


# Segoe Fluent Icons / Segoe MDL2 Assets code points for Connect's icon names.
GLYPHS = {name: chr(point) for name, point in {
    "Back": 0xE72B,
    "Home": 0xE80F, "Worlds": 0xE774, "Hosting": 0xE968, "Settings": 0xE713, "Diagnostics": 0xE9D9,
    "External": 0xE8A7, "More": 0xE712, "Expand": 0xE70D, "Collapse": 0xE70E, "ClosePane": 0xE89F, "OpenPane": 0xE8A0, "Chevron": 0xE76C, "Play": 0xE768, "Plus": 0xE710,
    "Check": 0xE73E, "Alert": 0xE7BA, "Copy": 0xE8C8, "Folder": 0xE8B7, "Refresh": 0xE72C, "Link": 0xE71B,
    "Storage": 0xEDA2, "Info": 0xE946, "Close": 0xE711, "Friends": 0xE716, "Users": 0xE716, "Download": 0xE896,
    "Upload": 0xE898, "Help": 0xE897, "Search": 0xE721, "Menu": 0xE700, "Save": 0xE74E, "Stop": 0xE71A,
    "Moon": 0xE708, "Shield": 0xEA18, "Box": 0xE7B8, "Clock": 0xE823, "Puzzle": 0xEA86, "Chat": 0xE8BD,
    "Lock": 0xE72E, "Activity": 0xEC4A, "Bell": 0xEA8F, "ThumbUp": 0xE8E1, "ThumbDown": 0xE8E0, "Heart": 0xEB51,
    "Key": 0xE8D7, "Cpu": 0xE950, "Sparkle": 0xE734, "Code": 0xE943, "Document": 0xE8A5, "Games": 0xE7FC,
    "FullScreen": 0xE740, "LeaveFullScreen": 0xE73F,
}.items()}
_icon_family = None


def icon_family():
    """The icon font this PC has: Segoe Fluent Icons (Windows 11), Segoe MDL2 Assets (Windows 10), or ""."""
    global _icon_family
    if _icon_family is None:
        families = set(QFontDatabase.families())
        typography = TOKENS["typography"]
        _icon_family = next((name for name in (typography["icons"], typography["iconsFallback"])
                             if name in families), "")
    return _icon_family


# The filled icon set (Phosphor Icons 2.1.1, MIT; assets/icons). Connect's names on the left; the line glyphs
# not listed (chevrons, close, plus, check, more, back, the window buttons) stay thin Segoe glyphs.
FILLED = {
    "OpenPane": "sidebar", "ClosePane": "sidebar", "Trash": "trash", "Wrench": "wrench", "Share": "share",
    "Home": "home", "Worlds": "globe", "Hosting": "pc", "Settings": "gear", "Diagnostics": "activity",
    "External": "ext", "Play": "play", "Alert": "alert", "Folder": "folder", "Refresh": "refresh", "Link": "link",
    "Storage": "drive", "Info": "info", "Friends": "users", "Users": "users", "Download": "update",
    "Help": "help", "Search": "search", "Menu": "menu", "Save": "save", "Stop": "stop", "Moon": "moon",
    "Shield": "shield", "Box": "pkg", "Clock": "clock", "Puzzle": "puzzle", "Chat": "chat", "Lock": "lock",
    "Activity": "activity", "Bell": "bell", "Heart": "heart", "Support": "heart",
    "Cpu": "pc", "Games": "game", "News": "megaphone", "Sparkle": "spark", "Code": "code", "Document": "file",
    "CloudDownload": "cloud", "Rocket": "rocket", "UserPlus": "userplus", "User": "user",
    "SignOut": "logout", "Pcs": "laptop", "Mail": "send",
}
ICONS = Path(__file__).with_name("assets") / "icons"
_filled = {}   # (name, tone, size, ratio) -> QPixmap: each drawn once


_filled_files = {}   # name -> its filled icon file or None: the disk is asked once (it was on every paint)


def filled_name(name):
    """The filled icon file for ``name`` (Connect's name, or the file's own), or None."""
    if not name:
        return None
    if name not in _filled_files:
        file = FILLED.get(name, name.lower())   # the files are lower case: found the same on every system
        _filled_files[name] = file if (ICONS / f"{file}.svg").is_file() else None
    return _filled_files[name]


@ends_painters
def filled_pixmap(name, tone, size, ratio=2.0):
    file = filled_name(name)
    if file is None:
        return None
    tint = color(tone)
    key = (file, tint.name(QColor.NameFormat.HexArgb), float(size), ratio)
    picture = _filled.get(key)
    if picture is None:
        from PySide6.QtCore import QByteArray
        from PySide6.QtSvg import QSvgRenderer
        svg = (ICONS / f"{file}.svg").read_text(encoding="utf-8").replace("currentColor", tint.name())
        picture = QPixmap(int(round(size * ratio)), int(round(size * ratio)))
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(tint.alphaF())
        QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(painter, QRectF(0, 0, size, size))
        painter.end()
        if len(_filled) > 512:
            _filled.clear()
        _filled[key] = picture
    return picture


@ends_painters
def glyph_pixmap(name, tone, size, ratio=2.0):
    """``name``'s icon drawn in ``tone`` at ``size`` logical pixels: the filled set's where it has one, else the
    icon font's glyph, or None without either."""
    picture = filled_pixmap(name, tone, size, ratio)
    if picture is not None:
        return picture
    family = icon_family()
    character = GLYPHS.get(name)
    if not family or character is None:
        return None
    image = QPixmap(int(size * ratio), int(size * ratio))
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    face = QFont(family)
    face.setPixelSize(round(size))
    painter.setFont(face)
    painter.setPen(color(tone))
    painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, character)
    painter.end()
    return image


def glyph(name, tone="muted", size=18):
    pixmap = glyph_pixmap(name, tone, size)
    return QIcon(pixmap) if pixmap is not None else QIcon()


# Base classes ------------------------------------------------------------------------------------
class SoftButton(QPushButton):
    """Every Connect button's base (the plan's step 1): it paints itself and fades between its colours.

    ``kind``: "glass" (the plain button: Glass with a crimson hairline), "primary" (filled accentDark, white
    words; one per page), "ghost" (no fill until hovered: icon buttons and menu rows), "tile" (a large glass
    tile). ``icon_name`` draws a glyph before the words; a button with no words is a square icon button.
    ``text()`` stays the plain words for screen readers and tests."""

    STYLES = {
        # kind: (radius, padding x, padding y, type role)
        "glass": (SHAPE["button"][0], SHAPE["button"][1], SHAPE["button"][2], "button"),
        "primary": (SHAPE["primary"][0], SHAPE["primary"][1], SHAPE["primary"][2], "bigButton"),
        "ghost": (SHAPE["button"][0], 12, 8, "button"),
        "tile": (SHAPE["tile"][0], SHAPE["tile"][1], SHAPE["tile"][2], "menuItem"),
    }

    def __init__(self, text="", kind="glass", icon_name=None, icon_size=None, parent=None):
        super().__init__(text, parent)
        self.kind = kind
        self.icon_name = icon_name
        self.icon_size = icon_size or (18 if not text else 14)
        self.role = self.STYLES[kind][3]
        self.pad = self.STYLES[kind][1:3]   # inside padding, x and y
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setProperty("soft", True)
        self.hover = Tween(self, 0.0, "press")
        self.press = Tween(self, 0.0, "press")
        self.hover.changed.connect(self.update)
        self.press.changed.connect(self.update)
        self.pressed.connect(lambda: self.press.to(1.0, animate=False))
        self.released.connect(lambda: self.press.to(0.0))
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    # Colours, at rest / hovered / pressed --------------------------------------------------------
    def colours(self):
        if self.kind == "primary":
            rest = color("accentDark")
            return (rest, mix(rest, "#D61C28", 1.0), mix(rest, "#A8141F", 1.0), None, None, QColor("#FFFFFF"))
        if self.kind == "ghost":
            clear = color("rgba(255,255,255,0)")
            return (clear, color("rowHover"), color("rgba(255,255,255,0.03)"), None, None, None)
        return (color("glass"), color("glassHover"), color("glassPressed"), color("glassBorder"),
                color("rgba(255,255,255,0.18)"), None)

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.isEnabled():
            self.hover.to(1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.hover.to(0.0)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.EnabledChange and not self.isEnabled():
            self.hover.to(0.0, animate=False)
            self.press.to(0.0, animate=False)

    def sizeHint(self):
        pad_x, pad_y = self.pad
        metrics = QFontMetricsF(font(self.role, self.font()))
        height = round(max(metrics.height(), self.icon_size) + 2 * pad_y)
        if not self.text():
            return QSize(round(self.icon_size + 2 * pad_x), height)
        width = metrics.horizontalAdvance(self.text()) + 2 * pad_x
        if self.icon_name:
            width += self.icon_size + 8
        return QSize(round(width) + 1, height)

    def minimumSizeHint(self):
        return self.sizeHint()

    @ends_painters
    def paintEvent(self, event):
        radius = self.STYLES[self.kind][0]
        rest, hovered, pressed, border, border_hover, words = self.colours()
        fill = mix(mix(rest, hovered, self.hover.value), pressed, self.press.value)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(DISABLED_OPACITY)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if border is not None:
            painter.setPen(QPen(border, 1))   # hover fades the fill only: the hairline never changes
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, radius, radius)
        if words is not None:
            tone = words
        elif self.kind == "ghost":
            tone = mix("muted", "text", self.hover.value)
        else:
            tone = color("text")
        face = font(self.role, self.font())
        metrics = QFontMetricsF(face)
        text = self.text()
        size = self.icon_size
        busy = bool(self.property("busy"))   # a spinner (components.update_busy) takes the icon's place
        content = (metrics.horizontalAdvance(text) if text else 0) + ((size + (8 if text else 0))
                                                                      if self.icon_name or busy else 0)
        x = (rect.width() - content) / 2 + rect.left()
        if self.icon_name or busy:
            pixmap = glyph_pixmap(self.icon_name, tone, size) if self.icon_name and not busy else None
            if pixmap is not None:
                painter.drawPixmap(QPointF(round(x), round((self.height() - size) / 2)), pixmap)
            x += size + (8 if text else 0)
        if text:
            painter.setFont(face)
            painter.setPen(tone)
            painter.drawText(QRectF(x, 0, rect.right() - x, self.height()),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


class GlassCard(QFrame):
    """Mossort's glass card: Glass fill, a 1 px crimson hairline, radius 16, 24 px inside. ``solid`` uses the
    opaque equivalent (#171415) where something translucent would leave ghosts while it moves."""

    def __init__(self, parent=None, solid=False, spacing=12):
        super().__init__(parent)
        self.solid = solid
        self.setObjectName("glass")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        radius, padding = SHAPE["card"]
        self.radius = radius
        layout = QVBoxLayout(self)
        layout.setContentsMargins(padding, padding, padding, padding)
        layout.setSpacing(spacing)

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color("glassBorder"), 1))
        painter.setBrush(color("solidCard" if self.solid else "glass"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.radius, self.radius)


# Page arrival and scrolling ----------------------------------------------------------------------
class PageEnter(QWidget):
    """The page change: a 280 ms cross-fade with no movement (Mossort 400ba96).

    Two pictures are made once when the page changes, each already laid over the background: the page being
    left and the page arriving. Every frame then copies the first and lays the second over it at the step's
    opacity: one copy and one blend of the stack's area, about 5 ms at 4K, so the fade holds 60 frames a
    second on a maximized 4K window. The real page is under it all along and takes over when the run ends,
    so nothing is ever half laid out on screen and no translucent layer is left behind (no ghosts).
    Should a frame still take longer than SLOW_MS (a slow PC), the real page takes over at once."""

    SLOW_MS = 24
    ended = Signal()   # the fade is over (or was cut short): the real page is on screen

    def __init__(self, backdrop, stack):
        super().__init__(backdrop)
        self.backdrop = backdrop
        self.stack = stack
        self.shot = None      # the arriving page over the background
        self.old = None       # the page being left over the background
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.tween = Tween(self, 1.0, "page", big="page")
        self.tween.changed.connect(self._frame)
        self.tween.finished.connect(self.done)
        self.slow_frames = 0
        stack.installEventFilter(self)
        self.hide()

    @property
    def running(self):
        return self.tween.running

    def background(self):
        background = getattr(self.backdrop, "cache", None)
        if background is None or background.isNull() or background.size() != (
                self.backdrop.size() * self.backdrop.devicePixelRatioF()):
            background = self.backdrop.render_background()
            self.backdrop.cache = background
        return background

    def stack_area(self):
        """The stack's rectangle on the backdrop (the stack sits inside the window's shell, under the top bar)."""
        return QRect(self.stack.mapTo(self.backdrop, QPoint(0, 0)), self.stack.size())

    @ends_painters
    def picture(self, page):
        """``page`` laid over the background, as one opaque picture of the stack's area."""
        from PySide6.QtGui import QImage
        ratio = self.devicePixelRatioF()
        area = self.stack_area()
        image = QImage(area.size() * ratio, QImage.Format.Format_RGB32)
        image.setDevicePixelRatio(ratio)
        painter = QPainter(image)
        background = self.background()
        scale = background.devicePixelRatio()
        painter.drawPixmap(QRectF(0, 0, area.width(), area.height()), background,
                           QRectF(area.x() * scale, area.y() * scale, area.width() * scale, area.height() * scale))
        if page is not None:
            page.render(painter, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
        painter.end()
        image.setDevicePixelRatio(1.0)   # drawn in device pixels (see paint_frame)
        return QPixmap.fromImage(image)

    def leave(self, page):
        """Called just before the stack changes page: the picture to fade from (what is on screen now)."""
        self.leaving = None
        if page is None or duration("page") <= 0 or not self.stack.isVisible():
            return
        if self.running and self.shot is not None:
            self.leaving = self.mixed()   # a change during a fade starts from what is on screen
        else:
            self.leaving = self.on_screen() or self.picture(page)

    def on_screen(self):
        """The stack's area as the window last drew it, copied from the window's backing store: about 5 ms at
        2560 x 1440, where drawing the page again took 30-50 ms (a heavy page such as Home). None when the
        backing store can't be read (then the page is drawn again)."""
        from PySide6.QtGui import QImage
        try:
            window = self.stack.window()
            store = window.backingStore()
            device = store.paintDevice() if store is not None else None
            if not isinstance(device, QImage) or device.isNull():
                return None
            ratio = device.devicePixelRatio()
            corner = self.stack.mapTo(window, QPoint(0, 0))
            area = QRect(round(corner.x() * ratio), round(corner.y() * ratio),
                         round(self.stack.width() * ratio), round(self.stack.height() * ratio))
            if not device.rect().contains(area):
                return None
            picture = device.copy(area)
            picture.setDevicePixelRatio(1.0)   # drawn in device pixels (see paint_frame)
            return picture
        except (RuntimeError, AttributeError):
            return None

    def play(self, page):
        leaving, self.leaving = getattr(self, "leaving", None), None
        if page is None or duration("page") <= 0 or not self.stack.isVisible() or leaving is None:
            self.tween.stop()
            self.done()
            return
        # Everything laid out at the window's present size before the pictures are taken.
        if self.backdrop.layout() is not None:
            self.backdrop.layout().activate()
        if page.size() != self.stack.contentsRect().size():
            page.setGeometry(self.stack.contentsRect())
        from .components import lay_out_now
        lay_out_now()   # the picture is the page as it stays: after one pass its cards were still short
        self.old = leaving
        self.shot = self.picture(page)
        self.setGeometry(self.stack_area())
        self.slow_frames = 0
        self.paint_ms = 0.0
        from .frame_log import FRAMES
        FRAMES.start("page change")
        self.tween.stop()
        self.tween.value = self.tween.target = 0.0
        self.show()
        self.raise_()
        self.tween.to(1.0)

    @ends_painters
    def mixed(self):
        picture = QPixmap(self.old.size())
        painter = QPainter(picture)
        self.paint_frame(painter, self.tween.value, device=True)
        painter.end()
        return picture

    paint_ms = 0.0   # how long the last frame took to draw

    def _frame(self, _value):
        # update(), not repaint(): repaint() waited for the screen's flush inside the timer, 13-18 ms a frame
        # on a 2560 window at 150 %, so the fade's frames ran late (build9 measurement). Drawing is 4-5 ms.
        from .frame_log import FRAMES
        FRAMES.frame("page change", type(self.stack.currentWidget()).__name__)
        self.update()
        if self.paint_ms > self.SLOW_MS:
            self.slow_frames += 1
            if self.slow_frames >= 2:   # this PC can't hold the fade at this size: the page is there now
                self.tween.stop()
                self.tween.value = self.tween.target = 1.0
                self.done()

    def done(self):
        self.shot = None
        self.old = None
        self.hide()
        self.ended.emit()

    def eventFilter(self, watched, event):
        # The window changed size mid-run: the pictures no longer match, so the real page takes over now.
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move) and self.running:
            self.tween.stop()
            self.tween.value = self.tween.target = 1.0
            self.done()
        return False

    def paint_frame(self, painter, t, device=False):
        """The pictures are in device pixels and drawn 1:1: at a scaled display (150 %) a picture drawn through
        the painter's scale goes Qt's scaling path, three times slower (15 ms a frame at 4K instead of 5)."""
        painter.save()
        if not device:
            ratio = self.devicePixelRatioF()
            painter.scale(1 / ratio, 1 / ratio)
        if self.old is not None:
            if isinstance(self.old, QPixmap):
                painter.drawPixmap(0, 0, self.old)
            else:
                painter.drawImage(0, 0, self.old)   # copied from the backing store (on_screen)
        if self.shot is not None:
            painter.setOpacity(t)
            painter.drawPixmap(0, 0, self.shot)
        painter.restore()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        if event.rect() != self.rect():
            painter.setClipRect(event.rect())
        if self.old is None and self.shot is None:
            painter.drawPixmap(QRectF(self.rect()), self.background(), QRectF(
                self.x() * self.background().devicePixelRatio(), self.y() * self.background().devicePixelRatio(),
                self.width() * self.background().devicePixelRatio(),
                self.height() * self.background().devicePixelRatio()))
            return
        started = time.perf_counter()
        self.paint_frame(painter, self.tween.value)
        self.paint_ms = (time.perf_counter() - started) * 1000


PAGE_MOTION = os.environ.get("SHAREVER_PAGE_MOTION", "column")   # "column" (round 3) or "crossfade" (round 2)
# The page change is Mossort's (build11 feedback: ours felt jumpy, Mossort's is right): the page being left goes
# at once, the arriving one fades in over 220 ms while it settles 6 px up, on Mossort's ease (0.25, 0.1, 0.25, 1).
# (Round 3's fade-through, 70 ms out then 150 ms in over the bare backdrop, is gone.)
COLUMN_OUT_MS, COLUMN_IN_MS = 0, 220
COLUMN_RESCUE_MS = 2000   # a fade still up after this long is taken down, whatever its clock does
PAGE_RISE = 6        # px the arriving page settles up while it fades in (Mossort's EnterPage)
COLUMN_PAD = 24      # the column's picture reaches this far past its content (card shadows, a pill's glow)
STRIP_BUDGET_MS = 3.0   # the arriving page is drawn in strips, at most about this long per frame
HOLD_SHARE = 0.6        # while the fade holds on the backdrop, this share of a big-motion frame draws strips


class _ColumnRun:
    """The fade's clock, with a Tween's face for the tests (value, target, running, finish, stop)."""

    big = "page"   # repaints the whole column: steps at the clock's big-motion cadence

    def __init__(self, owner):
        self.owner = owner
        self.value = self.target = 1.0
        self.active = False

    @property
    def running(self):
        return self.active

    def finish(self):
        if self.active:
            self.owner.end()

    def stop(self):
        if self.active:
            self.owner.end()

    def _advance(self, now):
        self.owner.tick(now)


class ColumnFade(QWidget):
    """The page change, as Mossort does it: on the content column only, the page being left goes at once and
    the arriving one fades in over 220 ms while it settles PAGE_RISE px up, on Mossort's ease. Never two pages
    blended at once, and only the column's rectangle repaints (the sidebar, the top bar and the rest of the
    backdrop stay as they are).

    Nothing heavy happens on the click: the column on screen is copied from the window's backing store, and
    the arriving page is drawn into its picture a strip at a time, a few ms a frame, while the old column fades
    out. If it is not ready when the fade-out ends, the plain backdrop holds until it is. At the end the real
    page takes over a strip a frame (the picture is uncovered from the top), so no single frame repaints the
    whole column."""

    ended = Signal()

    def __init__(self, backdrop, stack):
        super().__init__(backdrop)
        self.backdrop = backdrop
        self.stack = stack
        self.tween = _ColumnRun(self)
        # The clock ends every fade. Should it ever stand still, the page still shows: never a black column.
        self.rescue = QTimer(self)
        self.rescue.setSingleShot(True)
        self.rescue.setInterval(COLUMN_RESCUE_MS)
        self.rescue.timeout.connect(self.end)
        self.old = None        # the column being left (device pixels, opaque, from the backing store)
        self.shot = None       # the arriving column (device pixels, over transparency), drawn in strips
        self.ground = None     # the backdrop under the column (device pixels)
        self.ground_at = QPoint(0, 0)   # where the column starts on it
        self.leaving = None
        self.page = None
        self.column = QRect()  # in the stack's coordinates
        self.drawn_to = 0      # the arriving picture is drawn down to this y (logical, in the column)
        self.strip = 96
        self.phase = "idle"
        self.mode = "pictures"   # or "cover" (a scaling that isn't a whole number: see play)
        self.uncovered = 0
        self.first_frame_ms = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        stack.installEventFilter(self)
        self.hide()

    @property
    def running(self):
        return self.tween.active

    # Pictures -------------------------------------------------------------------------------------
    def background(self):
        background = getattr(self.backdrop, "cache", None)
        if background is None or background.isNull() or background.size() != (
                self.backdrop.size() * self.backdrop.devicePixelRatioF()):
            background = self.backdrop.render_background()
            self.backdrop.cache = background
        return background

    @staticmethod
    def content_of(page):
        from .pages import Page
        if page is None:
            return None
        if isinstance(page, Page):
            return page
        return page.findChild(Page)

    def column_of(self, page):
        """``page``'s content column in the stack's coordinates (its margins left out), padded a little."""
        area = self.stack.contentsRect()
        content = self.content_of(page)
        if content is None or content.layout() is None or content.width() <= 0:
            return QRect(area)
        margins = content.layout().contentsMargins()
        left = content.mapTo(self.stack, QPoint(margins.left(), 0)).x()
        width = content.width() - margins.left() - margins.right()
        return QRect(left - COLUMN_PAD, area.top(), width + 2 * COLUMN_PAD, area.height()).intersected(area)

    def device_rect(self, rect):
        ratio = self.devicePixelRatioF()
        corner = self.stack.mapTo(self.backdrop, rect.topLeft())
        return QRect(round(corner.x() * ratio), round(corner.y() * ratio), round(rect.width() * ratio),
                     round(rect.height() * ratio))

    def on_screen(self, rect):
        """``rect`` of the stack as the window last drew it, copied from the backing store (a few ms)."""
        from PySide6.QtGui import QImage
        try:
            window = self.stack.window()
            store = window.backingStore()
            device = store.paintDevice() if store is not None else None
            if not isinstance(device, QImage) or device.isNull():
                return None
            ratio = device.devicePixelRatio()
            corner = self.stack.mapTo(window, rect.topLeft())
            area = QRect(round(corner.x() * ratio), round(corner.y() * ratio), round(rect.width() * ratio),
                         round(rect.height() * ratio))
            if not device.rect().contains(area):
                return None
            picture = device.copy(area)
            picture.setDevicePixelRatio(1.0)
            return picture
        except (RuntimeError, AttributeError):
            return None

    @ends_painters
    def picture(self, page):
        """``page``'s whole column at once (the page-ahead warm-up, and tests); the fade draws it in strips."""
        from PySide6.QtGui import QImage
        ratio = self.devicePixelRatioF()
        column = self.column_of(page)
        image = QImage(column.size() * ratio, QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        offset = page.mapFrom(self.stack, column.topLeft()) if page.isVisible() else column.topLeft()
        page.render(painter, QPoint(0, 0), QRegion(QRect(offset, column.size())),
                    QWidget.RenderFlag.DrawChildren)
        painter.end()
        return image

    # The run ----------------------------------------------------------------------------------------
    def leave(self, page):
        """Just before the stack changes page: the column on screen now, to fade out."""
        self.leaving = None
        if page is None or duration("page") <= 0 or not self.stack.isVisible():
            return
        if self.running:
            self.end()   # a change during a fade: the page on screen now is the one to leave
        self.leaving_page = page
        self.leaving = True

    def play(self, page):
        leaving, self.leaving = self.leaving, None
        if page is None or duration("page") <= 0 or not self.stack.isVisible() or leaving is None:
            self.end()
            return
        started = time.perf_counter()
        if self.backdrop.layout() is not None:
            self.backdrop.layout().activate()
        if page.size() != self.stack.contentsRect().size():
            page.setGeometry(self.stack.contentsRect())
        from .components import lay_out_now
        lay_out_now()   # the picture is the page as it stays: after one pass its cards were still short
        ratio = self.devicePixelRatioF()
        if abs(ratio - round(ratio)) > 1e-3:
            self.play_cover(page)
            return
        old_column = self.column_of(self.leaving_page)
        self.column = old_column.united(self.column_of(page))
        self.old = self.on_screen(self.column)
        if self.old is None:   # the backing store can't be read: no fade
            self.end()
            return
        from PySide6.QtGui import QImage
        ratio = self.devicePixelRatioF()
        background = self.background()
        # The backdrop's own picture, read in place: a copy of the column cost 3 ms of the click's frame at 4K.
        self.ground = background
        self.ground_at = self.device_rect(self.column).topLeft()
        self.shot = QImage(self.column.size() * ratio, QImage.Format.Format_ARGB32_Premultiplied)
        self.shot.setDevicePixelRatio(ratio)
        self.shot.fill(Qt.GlobalColor.transparent)
        self.page = page
        self.drawn_to = 0
        self.strip = 96
        self.hold_ticks = 0
        # A page's first render styles and lays out whatever it built since (a refreshed list's new rows):
        # paid here, on the click, so no frame of the fade waits for it. Pages shown ahead pay nothing.
        self.draw_strips(STRIP_BUDGET_MS, first=True)
        self.phase = "out" if COLUMN_OUT_MS > 0 else "hold"   # Mossort: the old page goes at once
        self.uncovered = 0
        self.started = time.perf_counter()
        self.phase_started = self.started
        # The old column, whole, until the first frame; with no fade-out, the backdrop at once.
        self.tween.value = self.tween.target = 1.0 if self.phase == "out" else 0.0
        self.tween.active = True
        self.first_frame_ms = None
        self.click_ms = (time.perf_counter() - started) * 1000
        self.setGeometry(QRect(self.stack.mapTo(self.backdrop, self.column.topLeft()), self.column.size()))
        self.show()
        self.raise_()
        self.watch_scroll(page)
        self.rescue.start()
        from .frame_clock import clock
        clock().add(self.tween)

    def watch_scroll(self, page):
        """build12 (the owner: a ghost and a jump when scrolling fast): a wheel turned right after a page change
        scrolled the real page under the fade's still picture of it, 120 px in 0.2 s, and the hand-over at the
        end showed the jump. Now a scroll during the fade lets the real page show at once (see _scrolled)."""
        self.unwatch_scroll()
        bar = page.verticalScrollBar() if hasattr(page, "verticalScrollBar") else None
        if bar is not None:
            bar.valueChanged.connect(self._scrolled)
            self.watched_bar = bar

    watched_bar = None

    def unwatch_scroll(self):
        bar, self.watched_bar = self.watched_bar, None
        if bar is not None:
            try:
                bar.valueChanged.disconnect(self._scrolled)
            except (RuntimeError, TypeError):
                pass

    def _scrolled(self, _value):
        """The arriving page moved under its picture: from here on the real page shows, under the backdrop's
        picture of the column fading away (as at 150 %), from where the fade is. Nothing stale stays up."""
        if not self.running or self.mode != "pictures":
            return
        if self.phase == "uncover":
            self.end()
            return
        if self.phase != "in":   # the old column still going, or the plain backdrop: the new one fades in now
            self.phase = "in"
            self.phase_started = time.perf_counter()
            self.tween.value = 0.0
        self.mode = "cover"
        self.old = self.shot = None
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)   # the real page shows through it
        self.setGeometry(QRect(self.stack.mapTo(self.backdrop, self.column.topLeft()), self.column.size()))
        self.update()

    def play_cover(self, page):
        """At 125 %, 150 % or 175 % a page drawn into a picture by strips doesn't line up with the page Qt
        draws (build11, 150 %: ~40 % of the column's pixels differed, so the hand-over at the end jumped).
        There no picture of the page is made: the real page is shown at once under the backdrop's own
        picture of the column, which fades away over the same 220 ms on the same ease. No rise (it would need
        a picture of the page), and nothing to hand over at the end."""
        self.column = self.column_of(page)
        background = self.background()
        # The backdrop's own picture, read in place: a copy of the column cost 3 ms of the click's frame at 4K.
        self.ground = background
        self.ground_at = self.device_rect(self.column).topLeft()
        self.old = self.shot = None
        self.page = page
        self.mode = "cover"
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)   # the real page shows through it
        self.phase = "in"
        self.started = self.phase_started = time.perf_counter()
        self.tween.value, self.tween.target = 0.0, 1.0
        self.tween.active = True
        self.first_frame_ms = None
        self.click_ms = 0.0
        self.setGeometry(QRect(self.stack.mapTo(self.backdrop, self.column.topLeft()), self.column.size()))
        self.show()
        self.raise_()
        self.unwatch_scroll()   # the real page is already what shows
        from .frame_clock import clock
        clock().add(self.tween)
        self.rescue.start()   # as in play: it ends by itself, whatever happens to the clock

    @ends_painters
    def draw_strips(self, budget_ms, first=False):
        """Draw the arriving page into its picture, strip by strip, for about ``budget_ms`` (``first``: one thin
        strip, whatever it costs)."""
        if self.shot is None or self.page is None or self.drawn_to >= self.column.height():
            return
        if first:
            self.strip, saved = 8, self.strip
            budget_ms = 0
        started = time.perf_counter()
        painter = QPainter(self.shot)
        per_row = None   # ms a row of the last strip took
        try:
            while self.drawn_to < self.column.height():
                height = min(self.strip, self.column.height() - self.drawn_to)
                if per_row is not None:
                    # 19 Dec: a strip of picture cards costs far more than one of words (the first frame into
                    # Worlds ran 20-22 ms). The next strip only starts when it should end within the budget;
                    # if not, it is cut to what fits, or left for the next frame.
                    left = budget_ms - (time.perf_counter() - started) * 1000
                    fits = int(left / per_row) if per_row > 0 else height
                    if fits < 8:
                        break
                    height = min(height, fits)
                source = QRect(self.page.mapFrom(self.stack, self.column.topLeft()) + QPoint(0, self.drawn_to),
                               QSize(self.column.width(), height))
                strip_start = time.perf_counter()
                self.page.render(painter, QPoint(0, self.drawn_to), QRegion(source), QWidget.RenderFlag.DrawChildren)
                took = (time.perf_counter() - strip_start) * 1000
                per_row = took / max(1, height)
                self.drawn_to += height
                if took > budget_ms and self.strip > 24:
                    self.strip = max(24, self.strip // 2)
                elif took < budget_ms / 3 and self.strip < 512:
                    self.strip *= 2
                if (time.perf_counter() - started) * 1000 >= budget_ms:
                    break
        except RuntimeError:   # the page went away mid-run
            self.drawn_to = self.column.height()
        finally:
            painter.end()
        if first:
            self.strip = saved

    def tick(self, _now):
        now = time.perf_counter()
        if self.first_frame_ms is None:
            self.first_frame_ms = (now - self.started) * 1000
        elapsed = (now - self.phase_started) * 1000
        if self.phase == "out":
            self.tween.value = 1.0 - _OUT_CURVE.valueForProgress(min(1.0, elapsed / COLUMN_OUT_MS))
            self.draw_strips(STRIP_BUDGET_MS)
            if elapsed >= COLUMN_OUT_MS:
                self.phase = "hold"
                self.phase_started = now
                self.tween.value = 0.0   # this frame shows the plain backdrop; the hold repaints nothing
        elif self.phase == "hold":   # the plain backdrop, until the arriving picture is drawn
            # Nothing on screen changes while it holds: no repaint (the backdrop is up since the fade-out's
            # last frame), and the frame's time goes to drawing the arriving page.
            from .frame_clock import clock
            self.tween.value = 0.0
            # The first frame of the hold also paints the window after the switch and runs the new page's
            # deferred layout (5-10 ms on Worlds' picture cards): it draws only a plain strip budget, so it
            # stays inside a frame (19 Dec: 20.8 and 21.6 ms frames in the release gate).
            first_hold = getattr(self, "hold_ticks", 1) == 0
            self.hold_ticks = getattr(self, "hold_ticks", 0) + 1
            self.draw_strips(STRIP_BUDGET_MS if first_hold
                             else max(STRIP_BUDGET_MS * 2, clock().big_period_ms() * HOLD_SHARE))
            if self.drawn_to < self.column.height():
                return
        if self.phase == "hold" and self.drawn_to >= self.column.height():
            self.phase = "in"
            self.phase_started = now
            elapsed = 0.0
        if self.phase == "in":
            self.tween.value = _IN_CURVE.valueForProgress(min(1.0, elapsed / COLUMN_IN_MS))
            if elapsed >= COLUMN_IN_MS:
                self.tween.value = 1.0
                if self.mode == "cover":   # the real page is already there: nothing to uncover
                    self.end()
                    return
                self.phase = "uncover"
        if self.phase == "uncover":   # the real page takes over a strip a frame, from the top
            self.uncovered += max(120, self.height() // 6)
            if self.uncovered >= self.height():
                self.end()
                return
            self.setGeometry(QRect(self.x(), self.y() + max(120, self.height() // 6), self.width(),
                                   self.height() - max(120, self.height() // 6)))
        self.update()

    def end(self):
        from .frame_clock import clock
        clock().remove(self.tween)
        self.rescue.stop()
        self.unwatch_scroll()
        was = self.tween.active
        self.tween.active = False
        self.tween.value = 1.0
        self.phase = "idle"
        self.old = self.shot = self.ground = None
        self.page = None
        if self.mode != "pictures":
            self.mode = "pictures"
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.hide()
        if was or True:
            self.ended.emit()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move) and self.running:
            self.end()
        return False

    def hideEvent(self, event):
        """The window went to the tray or was minimised in the middle of a page change: it ends there. The clock
        doesn't tick for a hidden window, so the page would otherwise come back half drawn."""
        super().hideEvent(event)
        if self.running:
            self.end()

    @ends_painters
    def paintEvent(self, event):
        if self.ground is None:
            return
        painter = QPainter(self)
        ratio = self.devicePixelRatioF()
        painter.scale(1 / ratio, 1 / ratio)
        top = round((self.y() - self.stack.mapTo(self.backdrop, self.column.topLeft()).y()) * ratio)
        source = QRect(0, top, round(self.width() * ratio), round(self.height() * ratio))
        ground = QRectF(source.translated(self.ground_at))
        target = QRectF(0, 0, source.width(), source.height())
        if self.mode == "cover":   # the backdrop over the real page, fading away
            painter.setOpacity(1.0 - self.tween.value)
            painter.drawPixmap(target, self.ground, ground)
            return
        painter.drawPixmap(target, self.ground, ground)
        if self.phase == "out" and self.old is not None:
            painter.setOpacity(self.tween.value)
            painter.drawImage(QPoint(0, 0), self.old, source)
        elif self.phase in ("in", "uncover") and self.shot is not None:
            painter.setOpacity(self.tween.value)
            # It settles PAGE_RISE px up as it fades in (whole device pixels: no blurred text on the way).
            rise = round(PAGE_RISE * (1.0 - self.tween.value) * ratio)
            painter.drawImage(QPoint(0, rise), self.shot, source)


_OUT_CURVE = _bezier((0.4, 0.0, 1.0, 1.0))
_IN_CURVE = _bezier((0.25, 0.1, 0.25, 1.0))   # Mossort's SoftEase


def pixel_grid(ratio):
    """The smallest whole number of logical pixels that is also a whole number of device pixels at ``ratio``
    (1 at 100 % and 200 %, 2 at 150 %, 4 at 125 % and 175 %). Scrolling by it keeps everything on the page at
    the same place within its device pixel, so a picture never shifts against its card's edge while moving."""
    for step in range(1, 9):
        if abs(step * ratio - round(step * ratio)) < 1e-3:
            return step
    return 1


GLIDE_CEILING_MS = 60_000   # not a motion: the most a glide's ticker may run; _step stops it far sooner


class SmoothScroll(QObject):
    """Mossort's wheel scrolling: a wheel notch glides to its place on an ease-out (fast at first, settling),
    about 180 ms. A further notch while it glides heads for the new place from where it is, at the speed it
    already has, so a quick run of notches or a flick is one even motion with no stall. It steps at every
    frame the screen can show, on whole device pixels. Touchpads, which already scroll smoothly, pass straight through."""

    LINES = 3
    _cut = set()   # the pages that lost their place since the last frame

    def __init__(self, area):
        super().__init__(area)
        self.area = area
        self.lost = None   # (where the page stood, the end it was cut to) while it is shorter for a moment
        self.bar = area.verticalScrollBar()
        self.position = float(self.bar.value())
        self.target = self.position
        self.origin = self.position
        self.speed = 0.0   # px per ms at the start of the current glide
        self.length = 0.0  # ms of the current glide
        self.began = 0.0   # FrameClock time the current glide began
        self.tail = None   # (FrameClock time, position) once the glide's last pixels go at the floor speed
        self.ticker = None
        self.bar.valueChanged.connect(self._moved)
        self.bar.rangeChanged.connect(self._shorter)
        area.viewport().installEventFilter(self)

    def _shorter(self, _low, high):
        """The page became shorter than where it stands (Qt moves it up right after this)."""
        value = self.bar.value()
        if value > high and not self.running:
            self.lost = (self.lost[0] if self.lost else value, high)
            self._cut.add(self)

    @classmethod
    def take_places_back(cls):
        """Before a frame: a page that was shorter only while it was made again stands where it stood."""
        while cls._cut:
            page = cls._cut.pop()
            if not shiboken6.isValid(page) or page.lost is None:
                continue
            (value, cut), page.lost = page.lost, None
            if page.bar.value() == cut < page.bar.maximum() and not page.running:
                page.bar.setValue(min(value, page.bar.maximum()))

    @classmethod
    def to_top(cls, area):
        """The page starts at its top, also when it was cut to there a moment ago."""
        for page in list(cls._cut):
            if shiboken6.isValid(page) and page.area is area:
                page.lost = None
        area.verticalScrollBar().setValue(0)

    SETTLED_MS = 420   # by then a page that was still being built has everything in its place

    @classmethod
    def bring(cls, area, widget, margin=24):
        """Glide the page until ``widget`` shows with ``margin`` around it, the shortest way; its top when it is
        taller than the page. Looked at once more when the page has settled (rows above it can still be on their way),
        unless the player has scrolled meanwhile."""
        page = area.widget()
        if page is None or not page.isAncestorOf(widget):
            return False

        def place():
            top = widget.mapTo(page, QPoint(0, 0)).y() - margin
            tall, room, bar = widget.height() + 2 * margin, area.viewport().height(), area.verticalScrollBar()
            now = bar.value()
            wanted = top if tall > room or top < now else max(now, top + tall - room)
            return max(bar.minimum(), min(bar.maximum(), wanted))

        def go():
            wanted, bar = place(), area.verticalScrollBar()
            if wanted == bar.value():
                return wanted
            smooth = next((child for child in area.children() if isinstance(child, cls)), None)
            if smooth is None or not area.isVisible() or duration("scroll") <= 0:
                bar.setValue(wanted)
            else:
                smooth.glide(wanted)
            return wanted

        left = go()

        def again():
            if shiboken6.isValid(widget) and shiboken6.isValid(area) and page.isAncestorOf(widget) \
                    and abs(area.verticalScrollBar().value() - left) <= 1:
                go()

        if area.isVisible():
            QTimer.singleShot(cls.SETTLED_MS, widget, again)
        return True

    @property
    def running(self):
        return self.ticker is not None and self.ticker.state() == QAbstractAnimation.State.Running

    def _moved(self, value):
        if not self.running:
            self.position = self.target = float(value)

    def grid(self):
        return pixel_grid(self.area.devicePixelRatioF())

    def place(self, value):
        """Put the page at ``value`` (logical px), rounded to whole device pixels."""
        grid = self.grid()
        bar = self.bar
        whole = int(round(value / grid) * grid)
        bar.setValue(max(bar.minimum(), min(bar.maximum(), whole)))

    def at(self, ms):
        """Where the glide is, and how fast it goes, ``ms`` into it: a cubic from ``origin`` at ``speed`` that
        comes to rest at ``target`` (with the starting speed an ease-out's, the curve is the ease-out itself)."""
        if self.length <= 0 or ms >= self.length:
            return self.target, 0.0
        s = ms / self.length
        lead = self.speed * self.length
        h00, h10, h01 = 2 * s ** 3 - 3 * s ** 2 + 1, s ** 3 - 2 * s ** 2 + s, -2 * s ** 3 + 3 * s ** 2
        d00, d10, d01 = 6 * s ** 2 - 6 * s, 3 * s ** 2 - 4 * s + 1, -6 * s ** 2 + 6 * s
        value = h00 * self.origin + h10 * lead + h01 * self.target
        speed = (d00 * self.origin + d10 * lead + d01 * self.target) / self.length
        return value, speed

    def glide(self, target):
        """Head for ``target`` from where the page is now, keeping the speed it has. One ticker runs for the
        whole motion: a notch only changes where it heads, so no frame is lost to a restart."""
        ms_total = duration("scroll")
        now = FrameClock.now()
        speed = 0.0
        if self.running:
            self.position, speed = self.at(now - self.began)
        self.origin = self.position
        self.began = now
        self.tail = None
        self.target = float(target)
        distance = self.target - self.origin
        fresh = 3 * distance / ms_total   # an ease-out's starting speed over the usual time
        if speed * distance > 0 and abs(speed) > abs(fresh):
            # Already faster than a fresh glide: keep that speed and take less time, so a flick never brakes
            # at a notch (an ease-out of the remaining way at this speed, no shorter than 90 ms).
            self.length = max(90.0, 3 * abs(distance) / abs(speed))
            self.speed = 3 * distance / self.length
        else:
            self.length = float(ms_total)
            self.speed = fresh
        if not self.running:
            # Every refresh: the page is opaque (16 Dec), so a step only moves pixels and paints the new strip.
            ticker = self.ticker = ClockAnimation(self)
            ticker.setDuration(GLIDE_CEILING_MS)   # ends itself when the glide is over (see _step)
            ticker.valueChanged.connect(lambda _value, ticker=ticker: self._step(ticker))
            ticker.start()

    def floor_speed(self):
        """px per ms: an ease-out's tail slows to nothing, so its last pixel steps came 20-50 ms apart (a late
        creep after the page seemed to stop, measured 16 Dec). Below this speed the glide finishes at it
        instead: one grid step at least every third refresh."""
        from .frame_clock import clock
        return self.grid() / (3 * max(1.0, clock().period_ms))

    def _step(self, ticker):
        if ticker is not self.ticker:
            return
        now = FrameClock.now()
        elapsed = now - self.began
        if self.tail is None and elapsed < self.length:
            value, speed = self.at(elapsed)
            if elapsed > 0 and abs(speed) < self.floor_speed() and abs(self.target - value) > 0:
                self.tail = (now, value)
        if self.tail is not None:
            since, start = self.tail
            way = self.target - start
            gone = self.floor_speed() * (now - since)
            done = gone >= abs(way)
            self.position = self.target if done else start + (gone if way > 0 else -gone)
        else:
            done = elapsed >= self.length
            self.position = self.target if done else self.at(elapsed)[0]
        if done:
            self.ticker = None
            ticker.stop()
        self.place(self.position)

    def stop(self):
        if self.ticker is not None:
            self.ticker.stop()
            self.ticker = None
        self.position = self.target = float(self.bar.value())

    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.Wheel or not event.pixelDelta().isNull() or duration("scroll") <= 0:
            return False
        if event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return False
        steps = event.angleDelta().y() / 120
        if steps == 0:
            return False
        FrameClock.wheel_turned()
        bar = self.bar
        start = self.target if self.running else float(bar.value())
        distance = steps * self.LINES * max(bar.singleStep(), 20)
        target = max(bar.minimum(), min(bar.maximum(), start - distance))
        if target == start:
            # At an end. While a glide still heads there the notch is ours: let through, Qt's own wheel
            # scrolling jumped the bar to the end and the glide's next step pulled it back, a jump backwards
            # under fast scrolling (build13, the owner: "it jumps on fast scrolling"). At rest, a parent may scroll.
            return self.running
        self.glide(target)
        return True


# Controls (the plan's step 3) --------------------------------------------------------------------
class Timeline(QObject):
    """A linear 0 → 1 run of ``ms``; ``step`` carries the linear progress, so one run can drive several
    properties on their own curves and lengths (a menu fades in 180 ms while it unfolds in 260)."""

    step = Signal(float)
    finished = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.animation = None
        self.progress = 1.0

    @property
    def running(self):
        return self.animation is not None and self.animation.state() == QVariantAnimation.State.Running

    def play(self, ms):
        self.stop()
        if ms <= 0:
            self._set(1.0)
            self.finished.emit()
            return
        animation = ClockAnimation(self)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setDuration(ms)
        animation.valueChanged.connect(lambda value: self._set(float(value)))
        animation.finished.connect(lambda: self._done(animation))
        self.animation = animation
        self._set(0.0)
        animation.start()

    def stop(self):
        if self.animation is not None:
            old, self.animation = self.animation, None
            old.stop()
            old.deleteLater()

    def finish(self):
        if self.running:
            self.stop()
            self._set(1.0)
            self.finished.emit()

    def _set(self, value):
        self.progress = value
        self.step.emit(value)

    def _done(self, animation):
        if animation is self.animation:
            self.animation = None
            self._set(1.0)
            self.finished.emit()


def part(progress, total_ms, ms, curve=None):
    """How far a ``ms`` long part that starts with a ``total_ms`` run has got at ``progress`` (0..1)."""
    if total_ms <= 0 or ms <= 0:
        return 1.0
    linear = max(0.0, min(1.0, progress * total_ms / ms))
    return curve.valueForProgress(linear) if curve is not None else linear


def add_grip(switch):
    """A switch's knob stretches 4 px while pressed and comes back when let go (80 ms)."""
    switch.grip = Tween(switch, 0.0, "press")
    switch.grip.changed.connect(switch.update)
    switch.pressed.connect(lambda: switch.grip.to(1.0))
    switch.released.connect(lambda: switch.grip.to(0.0))


class Switch(QPushButton):
    """Mossort's switch: a 40 x 20 track, a 12 px knob, radius 10; the knob glides and the track's colour
    fades in 220 ms. Checkable, so keyboard (Space) and screen readers work like any toggle button."""

    toggled_by_user = Signal(bool)

    def __init__(self, title="", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setAccessibleName(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setProperty("soft", True)
        self.setFixedSize(44, 28)
        self.knob = Tween(self, 0.0, "switch")
        self.hover = Tween(self, 0.0, "press")
        self.knob.changed.connect(self.update)
        self.hover.changed.connect(self.update)
        self.toggled.connect(lambda on: self.knob.to(1.0 if on else 0.0, animate=self.isVisible()))
        add_grip(self)

    def setChecked(self, on):
        """Set under blocked signals, ``toggled`` never comes: the knob is moved here, also in mid-glide."""
        super().setChecked(on)
        if self.knob.target != (place := 1.0 if self.isChecked() else 0.0):
            self.knob.to(place, animate=False)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.hover.to(1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.hover.to(0.0)

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(DISABLED_OPACITY)
        elif getattr(self, "quiet", False):   # it only shows a default nobody set (views/mod_form)
            painter.setOpacity(0.6)
        t = self.knob.value
        track = QRectF((self.width() - 40) / 2, (self.height() - 20) / 2, 40, 20)
        off_fill = mix("rgba(255,255,255,0.08)", "rgba(255,255,255,0.14)", self.hover.value)
        on_fill = mix("accentDark", "accent", self.hover.value)
        painter.setPen(QPen(mix("rgba(255,255,255,0.22)", "accentDark", t), 1))
        painter.setBrush(mix(off_fill, on_fill, t))
        painter.drawRoundedRect(track.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(mix("muted", "#FFFFFF", t))
        # The knob grows to 1.08 under the pointer and stretches 4 px while pressed (design spec A).
        grip = getattr(self, "grip", None)
        size = 12 * (1 + 0.08 * self.hover.value)
        width = size + 4 * (grip.value if grip is not None else 0.0)
        x = track.left() + 4 + (track.width() - 8 - width) * t - (size - 12) / 2 * (1 - 2 * t)
        painter.drawRoundedRect(QRectF(x, track.center().y() - size / 2, width, size), size / 2, size / 2)


class TabStrip(QWidget):
    """Mossort's tabs: a radius 12 strip with 4 px inside, 14 x 7 tabs (radius 8), and one selected
    background that slides to the chosen tab in 300 ms, from wherever it is."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QHBoxLayout
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(4, 4, 4, 4)
        self.row.setSpacing(2)
        self.tabs = {}
        self.current = None
        self.start = QRectF()
        self.end = QRectF()
        self.slide = Tween(self, 1.0, "tabs")
        self.slide.changed.connect(self.update)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def add(self, key, text, action):
        tab = QPushButton(text)
        tab.setObjectName("tab")
        tab.setProperty("soft", True)
        tab.setCursor(Qt.CursorShape.PointingHandCursor)
        tab.setCheckable(True)
        tab.setFont(font("body", self.font()))
        bold = QFont(tab.font())
        bold.setWeight(QFont.Weight.DemiBold)   # the chosen tab is 600: room for it, so its words never clip
        tab.setMinimumWidth(round(QFontMetricsF(bold).horizontalAdvance(text)) + 2 * 14 + 2)
        tab.clicked.connect(lambda _=False: action())
        self.tabs[key] = tab
        self.row.addWidget(tab)
        return tab

    def rename(self, key, text):
        """Another text on a tab ("Changed · 3"), with room for it; the chosen background follows."""
        tab = self.tabs[key]
        if tab.text() == text:
            return
        tab.setText(text)
        bold = QFont(tab.font())
        bold.setWeight(QFont.Weight.DemiBold)
        tab.setMinimumWidth(round(QFontMetricsF(bold).horizontalAdvance(text)) + 2 * 14 + 2)
        self.row.activate()
        self.follow()

    def selected_rect(self):
        """The chosen tab's place; none while it is greyed out (22 Dec: Browse's sorts during a word search,
        which ranks by best match, still showed Most popular as chosen)."""
        tab = self.tabs.get(self.current)
        return QRectF(tab.geometry()) if tab is not None and not tab.isHidden() and tab.isEnabled() else QRectF()

    def select(self, key, animate=True):
        for name, tab in self.tabs.items():
            tab.setChecked(name == key)
        if key == self.current and not self.slide.running:
            return
        self.current = key
        target = self.selected_rect()
        if not animate or not self.isVisible() or self.end.isEmpty():
            self.slide.stop()
            self.start = self.end = target
            self.slide.value = self.slide.target = 1.0
            self.update()
            return
        self.start = self.rect_at(self.slide.value)
        self.end = target
        self.slide.stop()
        self.slide.value = self.slide.target = 0.0
        self.slide.to(1.0)

    def rect_at(self, t):
        a, b = self.start, self.end
        return QRectF(a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t,
                      a.width() + (b.width() - a.width()) * t, a.height() + (b.height() - a.height()) * t)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.follow()

    def showEvent(self, event):
        super().showEvent(event)
        self.follow()

    def follow(self):
        target = self.selected_rect()
        if self.slide.running:
            self.end = target
        else:
            self.start = self.end = target
            self.update()

    def event(self, event):
        if event.type() == QEvent.Type.LayoutRequest:
            result = super().event(event)
            self.follow()
            return result
        return super().event(event)

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color("glassBorder"), 1))
        painter.setBrush(color("glass"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        rect = self.rect_at(self.slide.value)
        tab = self.tabs.get(self.current)
        if not rect.isEmpty() and tab is not None and tab.isEnabled():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color("glassHover"))   # the selected tab: Glass hover, not an accent fill
            painter.drawRoundedRect(rect, 8, 8)


# Menus -------------------------------------------------------------------------------------------
class MenuMotion(QObject):
    """Mossort's unfolding menus for any QMenu: it opens in 260 ms, revealed top-down from 65 % hidden while
    it slides 8 px down into place and fades in over the first 180 ms; it closes in 200 ms on the close
    curve, folding up to 55 % hidden, 6 px up and fading out.

    The menu itself hides at once when it closes (so Qt's popup handling stays exactly as it was); its
    picture plays the close over the window it came from."""

    def __init__(self, menu, owner=None):
        super().__init__(owner if owner is not None else menu)
        self.menu = menu
        self.timeline = Timeline(self)
        self.timeline.step.connect(self._open_step)
        self.timeline.finished.connect(self._opened)
        self.base = None
        self.ghost = None
        if owner is None:   # a QMenu: its own Show and Hide; a Select calls in itself
            menu.installEventFilter(self)

    @classmethod
    def of(cls, menu):
        motion = menu.findChild(MenuMotion)
        return motion if motion is not None else cls(menu)

    @property
    def running(self):
        return self.timeline.running

    def eventFilter(self, watched, event):
        if watched is self.menu and event.type() == QEvent.Type.MouseButtonPress:
            # A click on the button that opened the menu only closes it: the click is not passed on to the
            # button, which would open the menu again at once.
            trigger = self.menu.parentWidget()
            point = event.globalPosition().toPoint()
            on_trigger = (trigger is not None and trigger.isVisible() and not self.menu.geometry().contains(point)
                          and trigger.rect().contains(trigger.mapFromGlobal(point)))
            self.menu.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, on_trigger)
        if watched is self.menu:
            if event.type() == QEvent.Type.Show:
                self.base = self.menu.pos()
                if duration("menuOpen") > 0:
                    self._open_step(0.0)
                    self.timeline.play(duration("menuOpen"))
            elif event.type() == QEvent.Type.Hide:
                was_open = self.timeline.running or self.base is not None
                self.timeline.stop()
                self.menu.clearMask()
                if was_open and duration("menuClose") > 0:
                    self._close_picture()
                self.base = None
                self.menu.setWindowOpacity(1.0)
        return False

    def _open_step(self, progress):
        menu = self.menu
        if self.base is None:
            return
        unfold = part(progress, MS["menuOpen"], MS["menuOpen"], soft_ease())
        shown = 0.35 + 0.65 * unfold
        height = max(1, round(menu.height() * shown))
        if progress >= 1.0:
            menu.clearMask()
        else:
            from PySide6.QtGui import QRegion
            menu.setMask(QRegion(0, 0, menu.width(), height))
        menu.move(self.base.x(), self.base.y() - round(8 * (1 - unfold)))
        menu.setWindowOpacity(part(progress, MS["menuOpen"], MS["menuFade"], soft_ease()))

    def _opened(self):
        if self.base is not None:
            self.menu.clearMask()
            self.menu.move(self.base)
            self.menu.setWindowOpacity(1.0)

    def _close_picture(self):
        """Play the close as a picture over the window below the menu."""
        host = self.menu.parentWidget().window() if self.menu.parentWidget() is not None else None
        if host is None or not host.isVisible():
            return
        picture = self.menu.grab()
        if picture.isNull():
            return
        top_left = host.mapFromGlobal(self.base if self.base is not None else self.menu.pos())
        if self.ghost is not None and shiboken6.isValid(self.ghost):
            self.ghost.deleteLater()
        self.ghost = MenuGhost(host, picture, top_left)


class Select(QComboBox):
    """A select whose list is the shared Popover (build9 feedback): it opens under the field, its arrow turns up
    while it is open, and a press on the field while it is open closes it."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .popover import Chevron
        self.chevron = Chevron(12, parent=self)
        self._list = None

    def shown_text(self):
        """The chosen entry as the field shows it: with "…" where there is no room for all of it."""
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        room = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                           QStyle.SubControl.SC_ComboBoxEditField, self).width() - 2
        words = self.currentText() if self.currentIndex() >= 0 else self.placeholderText()   # "Pick a crew"
        return self.fontMetrics().elidedText(words, Qt.TextElideMode.ElideRight, max(0, room))

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QStylePainter(self)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        option.currentText = self.shown_text()
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)
        painter.end()

    def event(self, event):
        """A shortened entry says all of itself in the tooltip, unless the field has one of its own."""
        if event.type() == QEvent.Type.ToolTip and not self.toolTip() and self.shown_text() != self.currentText():
            from .components import plain_tip
            QToolTip.showText(event.globalPos(), plain_tip(self.currentText()), self)
            return True
        return super().event(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.chevron.move(self.width() - 10 - self.chevron.width(), (self.height() - self.chevron.height()) // 2)

    def popup_list(self):
        if self._list is None:
            from .popover import PopMenu
            self._list = PopMenu(self, "selectList")
            self._list.chevron = self.chevron
        return self._list

    _items = None   # the items the list was built for: rebuilt only when they change
    WHY = Qt.ItemDataRole.UserRole + 53   # why an entry can't be chosen (refuse)

    def refuse(self, index, why=""):
        """Turn an entry off and say why, on a line under it; with no ``why`` it can be chosen again."""
        self.setItemData(index, why, self.WHY)
        self.model().item(index).setEnabled(not why)

    def sync_list(self):
        """The list's rows for the present items, built only when the items changed; the tick follows the
        current item."""
        menu = self.popup_list()
        model = self.model()
        item = getattr(model, "item", None)
        items = tuple((self.itemText(index), item is None or model.item(index) is None or model.item(index).isEnabled(),
                       self.itemData(index, self.WHY) or "") for index in range(self.count()))
        if items != self._items:
            self._items = items
            menu.clear()
            from .popover import refuse
            for index, (text, enabled, why) in enumerate(items):
                action = menu.addAction(text)
                action.setCheckable(True)
                refuse(action, why)
                action.setEnabled(enabled)
                action.triggered.connect(lambda _checked=False, i=index: self.choose(i))
        for index, action in enumerate(menu.actions()):
            if action.isChecked() != (index == self.currentIndex()):
                action.setChecked(index == self.currentIndex())
        menu.fixed_width = max(self.width(), menu.sizeHint().width())
        return menu

    def prepare(self):
        """Build, style and lay out the list while nothing moves (the window's idle warm-up), so opening it
        only draws it."""
        menu = self.sync_list()
        if menu.is_open():
            return
        menu._rebuild_if_needed()
        for widget in [menu, menu.body] + menu.body.findChildren(QWidget):
            widget.ensurePolished()
        if menu.body.layout() is not None:
            menu.body.layout().activate()
        menu.body.adjustSize()

    def showPopup(self):   # noqa: N802 - Qt's name
        menu = self.popup_list()
        if menu.is_open():
            return
        self.sync_list()
        menu.open(align="left")

    def choose(self, index):
        if index != self.currentIndex():
            self.setCurrentIndex(index)
        self.activated.emit(index)
        self.textActivated.emit(self.itemText(index))

    def hidePopup(self):   # noqa: N802
        if self._list is not None:
            self._list.close_popup()


class MenuGhost(QWidget):
    """A closing menu's picture: 200 ms, ease-in-out, folding up to 55 % hidden, 6 px up, fading."""

    def __init__(self, host, picture, top_left):
        super().__init__(host)
        self.picture = picture
        ratio = picture.devicePixelRatio()
        self.size_ = QSize(round(picture.width() / ratio), round(picture.height() / ratio))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(top_left.x(), top_left.y() - 6, self.size_.width(), self.size_.height() + 6)
        self.timeline = Timeline(self)
        self.timeline.step.connect(lambda _: self.update())
        self.timeline.finished.connect(self.deleteLater)
        self.show()
        self.raise_()
        self.timeline.play(MS["menuClose"])

    @property
    def running(self):
        return self.timeline.running

    @ends_painters
    def paintEvent(self, event):
        t = in_out_ease().valueForProgress(self.timeline.progress)   # folding: ease-in-out
        painter = QPainter(self)
        painter.setOpacity(1 - t)
        shown = 1 - 0.45 * t
        height = self.size_.height() * shown
        painter.setClipRect(QRectF(0, 0, self.width(), 6 + height - 6 * t))
        painter.drawPixmap(QPointF(0, 6 - 6 * t), self.picture)


def styled_menu(menu):
    """Give ``menu`` Mossort's popup surface and motion; returns the menu."""
    menu.setObjectName(menu.objectName() or "popup")
    menu.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    menu.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
    menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    MenuMotion.of(menu)
    return menu


# Dialog backdrop ---------------------------------------------------------------------------------
class Scrim(QWidget):
    """The 50 % black over the window while a dialog is open: fades in with the dialog (220 ms) and out
    when it closes.

    While it fades it shows a picture of the window taken once, darkened by the step: a translucent layer over
    the live window had every widget under it repainted each frame (18 ms for a maximized 4K window). Once in
    place it is a plain translucent layer again, so the window under it stays live."""

    def __init__(self, host):
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(host.rect())
        self.shot = None
        self.level = Tween(self, 0.0, "dialog")
        self.level.changed.connect(self.update)
        self.level.finished.connect(self._settled)
        host.installEventFilter(self)
        self._picture()
        self.show()
        self.raise_()
        self.level.to(1.0)

    def _picture(self):
        """The window as it is now (without this layer), for the frames of a fade."""
        if duration("dialog") <= 0 or not self.parentWidget().isVisible():
            self.shot = None
            return
        hidden = self.isVisible()
        if hidden:
            self.hide()
        self.shot = self.parentWidget().grab()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        if hidden:
            self.show()
            self.raise_()

    def _live(self):
        self.shot = None
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.update()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
            if self.shot is not None:
                self._live()
        return False

    def leave(self):
        self._picture()
        self.level.to(0.0, name="toastOut")

    def _settled(self):
        if self.level.value <= 0.0:
            self.hide()
            self.deleteLater()
        else:
            self._live()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        if self.shot is not None:
            blit(painter, self.shot)
        painter.fillRect(self.rect(), QColor(0, 0, 0, round(128 * self.level.value)))
