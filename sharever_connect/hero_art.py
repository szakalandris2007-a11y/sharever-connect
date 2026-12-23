"""The hero cards' art (round 3 design): one switch picks it for Home and Support together.

``ART`` is "ark" (version 7, the default: cut from the website's crimson ARK art, a T-rex roaring at the
sunset on Home and a temple with long-necks on Support; built PNGs in assets/hero), "dusk" (version 6: a painted dusk with friends on a hill, a sun or a heart; built PNGs
in assets/hero, game-general), "dusk1" (the first dusk, drawn from SVG, with dino silhouettes), "bighead" (a
large rex or parasaur head over a red glow) or "current" (the art before round 3). The art is drawn once per
card size, 1:1 in device pixels: anchored to the card's right and bottom edges, scaled by max(1, height / 232) (the painted art: by height / 232, so a shorter card shows it whole)
and never stretched, faded in from the left (alpha 0 at the art's left edge, 1 from 34 % of its width) and
clipped to the card's rounded corners. Cards narrower than 820 px show no art."""

import os
import re
from pathlib import Path

from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .painting import ends_painters

ARTS = ("ark", "dusk", "dusk1", "bighead", "current")
PAINTED = ("ark", "dusk")   # built PNGs only: their glow and left fade are in the file
ART = os.environ.get("SHAREVER_HERO_ART", "ark") if os.environ.get("SHAREVER_HERO_ART") in ARTS else "ark"
HIDE_UNDER = 820     # card width
BASE_HEIGHT = 232    # the art's own height: taller cards scale it up
FADE_END = 0.34      # share of the art's width over which it fades in from the left
RADIUS = 15
EMBLEMS = Path(__file__).resolve().parent / "assets" / "emblems"

BIRD = "M0 7 L9 2 14 6 20 0 30 5 21 6 16 11 10 7z"
LONGNECK = ("M120 62 L104 50 90 43 70 37 52 40 40 28 30 12 22 5 12 3 6 6 5 10 14 13 20 14 28 30 38 50 42 58 42 80 "
            "51 80 54 60 74 62 77 80 87 80 90 60 104 60z")
REX = ("M0 44 L30 37 56 33 80 27 104 21 115 12 123 4 146 2 158 8 160 16 158 20 141 21 156 26 154 30 132 32 122 30 "
       "117 40 125 46 123 50 114 46 101 54 107 72 99 80 101 88 113 94 89 94 88 84 84 70 76 58 56 46 30 44zM84 58 L90 "
       "74 83 82 85 90 93 94 73 94 74 84 70 70 66 56z")
HEART = ("M50 90 C20 68 4 50 4 30 C4 14 16 4 30 4 C40 4 47 9 50 17 C53 9 60 4 70 4 C84 4 96 14 96 30 C96 50 80 68 "
         "50 90z")
RIDGE_FAR = "M150 232 L250 190 310 170 356 182 410 152 456 168 520 138 590 160 650 138 700 152 V232z"
RIDGE_MID = "M110 232 L210 200 300 186 380 180 470 178 550 180 610 176 660 184 700 176 V232z"
RIDGE_NEAR = "M40 232 L150 216 240 208 330 208 420 204 500 214 590 202 700 212 V232z"
RIDGE_FRONT = "M0 232 L120 226 300 222 480 227 700 219 V232z"
SKY = ('<linearGradient id="S" x1="0" y1="0" x2="0" y2="1">'
       '<stop offset="0" stop-color="#FF7A7F"/><stop offset=".55" stop-color="#E5202E"/>'
       '<stop offset="1" stop-color="#A8141F"/></linearGradient>')


def glow(cx, cy, r, inner, middle):
    return (f'<radialGradient id="G" gradientUnits="userSpaceOnUse" cx="{cx}" cy="{cy}" r="{r}">'
            f'<stop offset="0" stop-color="#E5202E" stop-opacity="{inner}"/>'
            f'<stop offset=".5" stop-color="#E5202E" stop-opacity="{middle}"/>'
            f'<stop offset="1" stop-color="#E5202E" stop-opacity="0"/></radialGradient>')


def shape(path, x, y, scale, fill, opacity=None):
    extra = f' fill-opacity="{opacity}"' if opacity is not None else ""
    return f'<path transform="translate({x},{y}) scale({scale})" d="{path}" fill="{fill}"{extra}/>'


def birds():
    return "".join(shape(BIRD, x, y, s, "#7A1620") for x, y, s in ((352, 58, 1.05), (388, 36, .75), (600, 48, .9)))


def emblem(name, x, y, scale):
    """An emblem's own paths, placed with a transform (its 256 box, as in assets/emblems)."""
    text = (EMBLEMS / f"emblem-{name}.svg").read_text(encoding="utf-8")
    inner = re.sub(r"^\s*<svg[^>]*>|</svg>\s*$", "", text.strip())
    return f'<g transform="translate({x},{y}) scale({scale})">{inner}</g>'


def svg(width, defs, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 232" width="{width}" height="232">'
            f'<defs>{defs}<clipPath id="box"><rect width="{width}" height="232"/></clipPath></defs>'
            f'<g clip-path="url(#box)">{body}</g></svg>')


def dusk_home():
    return svg(700, glow(470, 150, 320, .46, .14) + SKY, "".join((
        '<rect x="0" y="0" width="700" height="232" fill="url(#G)"/>',
        '<circle cx="470" cy="118" r="76" fill="url(#S)"/>',
        birds(),
        f'<path d="{RIDGE_FAR}" fill="#64111B"/>',
        shape(LONGNECK, 404, 84, 1.18, "#3A0B11"), shape(LONGNECK, 560, 128, .62, "#3A0B11"),
        f'<path d="{RIDGE_MID}" fill="#3A0B11"/>',
        shape(REX, 262, 140, .74, "#1F0709"),
        f'<path d="{RIDGE_NEAR}" fill="#1F0709"/>',
        f'<path d="{RIDGE_FRONT}" fill="#120405"/>')))


def dusk_support():
    # The sky gradient fills the heart: objectBoundingBox, as for the sun.
    return svg(700, glow(470, 140, 320, .46, .14) + SKY, "".join((
        '<rect x="0" y="0" width="700" height="232" fill="url(#G)"/>',
        shape(HEART, 392, 62, 1.56, "url(#S)"),
        birds(),
        f'<path d="{RIDGE_FAR}" fill="#64111B"/>',
        shape(LONGNECK, 418, 100, .98, "#3A0B11"), shape(LONGNECK, 366, 142, .48, "#3A0B11"),
        f'<path d="{RIDGE_MID}" fill="#3A0B11"/>',
        f'<path d="{RIDGE_NEAR}" fill="#1F0709"/>',
        f'<path d="{RIDGE_FRONT}" fill="#120405"/>')))


def bighead_home():
    return svg(560, glow(400, 120, 300, .42, .12), "".join((
        '<rect x="0" y="0" width="560" height="232" fill="url(#G)"/>',
        '<path d="M300 232 L420 0 560 0 560 232z" fill="#E5202E" fill-opacity=".05"/>',
        '<path d="M180 232 L360 40 470 232z" fill="#E5202E" fill-opacity=".05"/>',
        emblem("rex", 222, -44, 1.42))))


def bighead_support():
    return svg(560, glow(380, 130, 300, .36, .10), "".join((
        '<rect x="0" y="0" width="560" height="232" fill="url(#G)"/>',
        shape(HEART, 250, 50, 1.7, "#E5202E", .28),
        emblem("para", 300, 22, 1.02))))


SOURCES = {("dusk1", "home"): dusk_home, ("dusk1", "support"): dusk_support,
           ("bighead", "home"): bighead_home, ("bighead", "support"): bighead_support}
_renderers = {}
_pictures = {}


def renderer(art, page):
    key = (art, page)
    if key not in _renderers:
        _renderers[key] = QSvgRenderer(QByteArray(SOURCES[key]().encode("utf-8")))
    return _renderers[key]


def shown(width):
    return width >= HIDE_UNDER


HERO_PNGS = Path(__file__).resolve().parent / "assets" / "hero"
PNG_SCALES = (1, 1.5, 2, 3)
PNG_WIDTH = 700      # the painted art's own width at 1x (232 high)
CARD_SHADE = "#2A0A0E"   # the card's own gradient under the art, from the card's colour to this


def png_path(art, page, need):
    """The built PNG of ``art`` for ``page`` at or above scale ``need``, else the largest there is; None
    when the art has none."""
    found = [(scale, HERO_PNGS / f"art-{page}-{art}@{scale:g}x.png") for scale in PNG_SCALES]
    found = [(scale, path) for scale, path in found if path.is_file()]
    if not found:
        return None
    return next((path for scale, path in found if scale >= need - 1e-6), found[-1][1])


def painted_image(art, page, width, height):
    """The painted art at ``width`` x ``height`` device pixels: the file at or above that size, used 1:1 or
    scaled down smoothly once (only a card taller than the largest file scales it up)."""
    from PySide6.QtGui import QImage
    path = png_path(art, page, height / BASE_HEIGHT)
    if path is None:
        return None
    image = QImage(str(path))
    if image.isNull():
        return None
    image.setDevicePixelRatio(1.0)   # the file's "@2x" name would set 2
    if image.size() != QSize(width, height):
        image = image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    return image


@ends_painters
def svg_image(art, page, width, height):
    """An SVG art at ``width`` x ``height`` device pixels, at 16 bits a channel, faded in from the left."""
    from PySide6.QtGui import QImage
    image = QImage(width, height, QImage.Format.Format_RGBA64_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer(art, page).render(painter, QRectF(0, 0, width, height))
    fade = QLinearGradient(0, 0, width * FADE_END, 0)
    fade.setColorAt(0, QColor(0, 0, 0, 0))
    fade.setColorAt(1, QColor(0, 0, 0, 255))
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    painter.fillRect(QRectF(0, 0, width, height), fade)
    painter.end()
    return image


SCRIM = "#171415"       # the words' scrim (design call, round 3): the card's colour...
SCRIM_ALPHA = 0.62      # ...at this strength from the left edge to 60 px short of the words' right edge,
SCRIM_IN, SCRIM_OUT = 60, 150   # then fading to nothing 150 px past it
ANCHOR = {"home": 960}  # Home's picture sits as if the card were at least this wide (it loses its right edge)


def scrim(painter, width, height, text_right):
    """The scrim behind the words, over the art: solid to ``text_right`` - 60, clear at ``text_right`` + 150."""
    from PySide6.QtGui import QLinearGradient
    full = max(1.0, text_right + SCRIM_OUT)
    solid = max(0.0, text_right - SCRIM_IN) / full
    gradient = QLinearGradient(0, 0, full, 0)
    shade = QColor(SCRIM)
    shade.setAlphaF(SCRIM_ALPHA)
    clear = QColor(SCRIM)
    clear.setAlphaF(0.0)
    gradient.setColorAt(0, shade)
    gradient.setColorAt(solid, shade)
    gradient.setColorAt(1, clear)
    painter.fillRect(QRectF(0, 0, min(width, full), height), gradient)


@ends_painters
def picture(art, page, width, height, ratio, text_right=None):
    """The card-sized picture of ``art`` for ``page`` ("home" or "support"), or None for "current" or a narrow
    card. Made once per size and kept. With ``text_right`` (the words' right edge in the card) the words'
    scrim is laid over the art, in the same picture."""
    if art not in ARTS or art == "current" or not shown(width) or width <= 0 or height <= 0:
        return None
    key = (art, page, width, height, ratio, text_right)
    cached = _pictures.get(key)
    if cached is not None:
        return cached
    if len(_pictures) > 24:
        _pictures.clear()
    from PySide6.QtGui import QImage
    from .components import SURFACES
    from .theme import dither, dithered_gradient
    painted = art in PAINTED
    art_w0 = PNG_WIDTH if painted else renderer(art, page).viewBox().width()
    scale = height / BASE_HEIGHT if painted else max(1.0, height / BASE_HEIGHT)   # painted: always the card's full height
    art_w, art_h = art_w0 * scale, BASE_HEIGHT * scale
    device_w, device_h = round(width * ratio), round(height * ratio)
    image = painted_image(art, page, round(art_w * ratio), round(art_h * ratio)) if painted else \
        svg_image(art, page, round(art_w * ratio), round(art_h * ratio))
    if image is None:
        return None
    image.setDevicePixelRatio(ratio)
    corners = QPainterPath()
    corners.addRoundedRect(QRectF(0, 0, width, height).adjusted(1, 1, -1, -1), RADIUS, RADIUS)
    if painted:
        # The card's own gradient (dithered: no bands), then the painted art over it, then the words' scrim; at
        # 16 bits a channel and dithered once more, so the scrim's long fade shows no steps either.
        card = QImage(device_w, device_h, QImage.Format.Format_RGBA64_Premultiplied)
        card.fill(Qt.GlobalColor.transparent)
        card.setDevicePixelRatio(ratio)
        shade = dithered_gradient(device_w, device_h, QPointF(0, 0), QPointF(device_w, 0),
                                  ((0, SURFACES["hero"]), (0.5 if page == "home" else 0, SURFACES["hero"]),
                                   (1, CARD_SHADE)))
        shade.setDevicePixelRatio(ratio)
        painter = QPainter(card)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipPath(corners)
        painter.drawImage(QPointF(0, 0), shade)
        painter.drawImage(QPointF(max(width, ANCHOR.get(page, 0)) - art_w, height - art_h), image)
        if text_right is not None:
            scrim(painter, width, height, text_right)
            inside = QPainterPath()
            inside.addRoundedRect(QRectF(0, 0, device_w, device_h).adjusted(3, 3, -3, -3),
                                  (RADIUS - 1) * ratio, (RADIUS - 1) * ratio)
            painter.setClipping(False)
            painter.save()
            painter.resetTransform()
            dither(painter, QRectF(0, 0, device_w, device_h), inside)
            painter.restore()
        painter.end()
    else:
        # The card's colour, then the art, at 16 bits a channel and dithered, so its glow shows no bands.
        card = QImage(device_w, device_h, QImage.Format.Format_RGBA64_Premultiplied)
        card.fill(Qt.GlobalColor.transparent)
        card.setDevicePixelRatio(ratio)
        painter = QPainter(card)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipPath(corners)
        painter.fillRect(QRectF(0, 0, width, height), QColor(SURFACES["hero"]))
        painter.drawImage(QPointF(width - art_w, height - art_h), image)
        inside = QPainterPath()   # in device pixels, a pixel in from the corners' soft edge
        inside.addRoundedRect(QRectF(0, 0, device_w, device_h).adjusted(3, 3, -3, -3),
                              (RADIUS - 1) * ratio, (RADIUS - 1) * ratio)
        painter.setClipping(False)
        dither(painter, QRectF(0, 0, device_w, device_h), inside)
        painter.end()
    result = QPixmap.fromImage(card.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied))
    result.setDevicePixelRatio(ratio)
    _pictures[key] = result
    return result
