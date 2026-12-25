"""Pictures for the pages about people and what is to come (0.5.6): a map's picture at any size, faces in a row, tiles
in even columns. The plain tiles and rows are in parts.py."""


from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..components import COLORS, SURFACES, icon_pixmap, plain_tip
from ..painting import ends_painters
from .parts import GAP, PictureButton, _Lines

INNER = 15   # the corner inside a card's own 16 px one and its border


def map_of(ctx, world_id):
    """The map's name of a world in the Worlds list, or "" (then the picture is ARK's own)."""
    from .common import WORLDS
    from .state import map_name
    try:
        worlds = ctx.window.views[WORLDS].web.worlds
    except (AttributeError, IndexError, KeyError, TypeError):   # no Worlds list yet
        return ""
    wanted = str(world_id or "").lower()
    found = next((w for w in worlds or () if isinstance(w, dict) and str(w.get("worldId") or "").lower() == wanted),
                 None) if wanted else None
    key = (found or {}).get("mapId") or (found or {}).get("map")
    return map_name(key) if key else ""


class MapPicture(QWidget):
    """A map's picture that fills its place, darker at the foot, with a few words there. ``corners``: "top" (it heads a
    card) or "all". ``quiet``: dimmed, for what is gone."""

    def __init__(self, name="", height=104, corners="top", quiet=False):
        super().__init__()
        self.corners, self.quiet, self.words, self.place, self.picture = corners, quiet, "", None, None
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.set_map(name)

    def set_map(self, name):
        if name != self.place:
            from .. import map_art
            from ..map_tiles import _Picture
            self.place = name
            self.picture = _Picture(self, "card", map_art.card_key(name))
            self.update()

    def say(self, words):
        if words != self.words:
            self.words = words
            self.update()

    def shape(self):
        box, r = QRectF(self.rect()), INNER if self.corners == "top" else 12
        path = QPainterPath()
        path.addRoundedRect(box if self.corners == "all" else box.adjusted(0, 0, 0, r + 1), r, r)
        return path

    def ground(self, painter, box):
        self.picture.draw(painter, box)

    def paint_over(self, painter, box):
        """What a subclass draws on the picture, under its words."""

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect())
        painter.setClipPath(self.shape())
        self.ground(painter, box)
        if self.quiet:
            painter.fillRect(box, QColor(23, 20, 21, 120))
        shade = QLinearGradient(0, 0, 0, box.height())
        shade.setColorAt(0.35, QColor(12, 9, 10, 0))
        shade.setColorAt(1, QColor(12, 9, 10, 205))
        painter.fillRect(box, shade)
        self.paint_over(painter, box)
        if self.words:
            font = QFont(self.font())
            font.setPixelSize(15)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor(COLORS["text"]))
            room = box.adjusted(16, 0, -16, -10)
            painter.drawText(room, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom),
                             QFontMetrics(font).elidedText(self.words, Qt.TextElideMode.ElideRight, int(room.width())))


def own_scene(widget, key):
    """The picture drawn for this very place (assets/scenes/<key>.jpg), or None while there is none."""
    from .. import map_art
    from ..map_tiles import _Picture
    return _Picture(widget, "scene", key) if key and map_art.path("scene", key, 1) is not None else None


def draw_sign(painter, box, glyph, size=52, first=False):
    """A sign in a ring in the middle of ``box``: what stands where no picture is drawn yet."""
    middle = QRectF(box.center().x() - size / 2, box.center().y() - size / 2, size, size)
    painter.setPen(Qt.PenStyle.NoPen if first else QPen(QColor(255, 255, 255, 60), 1.5))
    painter.setBrush(QColor(COLORS["accent"]) if first else QColor(12, 9, 10, 150))
    painter.drawEllipse(middle)
    side = round(size * 0.42)
    painter.drawPixmap(middle.center() - QPointF(side / 2, side / 2), icon_pixmap(glyph, "#FFFFFF", side))


def dusk(painter, box):
    """The plain ground under a sign: the hero's dark red, lighter to the right."""
    shade = QLinearGradient(box.topLeft(), box.bottomRight())
    shade.setColorAt(0, QColor("#1D1214"))
    shade.setColorAt(1, QColor("#4A1119"))
    painter.fillRect(box, shade)


class ScenePicture(MapPicture):
    """A picture of its own for one place, or its sign on a plain ground while that isn't drawn."""

    def __init__(self, key="", glyph="", height=118, corners="top"):
        self.key = self.glyph = None
        super().__init__("", height, corners)
        self.set_scene(key, glyph)

    def set_scene(self, key, glyph):
        if (key, glyph) != (self.key, self.glyph):
            self.key, self.glyph = key, glyph
            self.picture = own_scene(self, key)
            self.update()

    def ground(self, painter, box):
        if self.picture is not None:
            self.picture.draw(painter, box)
            return
        dusk(painter, box)
        draw_sign(painter, box, self.glyph)


class DaysRing(QWidget):
    """How many of the 7 days are left, as a number in a ring that runs out."""

    SIZE, ALL = 40, 7

    def __init__(self, days):
        super().__init__()
        self.days = days
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAccessibleName("1 day left" if days == 1 else f"{days} days left")

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5)
        painter.setPen(QPen(QColor(255, 255, 255, 26), 4))
        painter.drawEllipse(box)
        tone = COLORS["warning"] if self.days <= 1 else COLORS["accentHighlight"]
        painter.setPen(QPen(QColor(tone), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(box, 90 * 16, round(-360 * 16 * min(1.0, self.days / self.ALL)))
        font = QFont(self.font())
        font.setPixelSize(14)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, str(self.days))


class Faces(QWidget):
    """Up to ``MOST`` people as initials that overlap a little, then "+3"."""

    MOST, SIZE, STEP = 5, 26, 19

    def __init__(self, people):
        super().__init__()
        from .friends import avatar_tone, initial
        people = tuple(people)
        shown = people if len(people) <= self.MOST else people[:self.MOST - 1]
        self.marks = [(initial(p), avatar_tone(p.user_id)) for p in shown]
        if len(people) > len(shown):
            self.marks.append((f"+{len(people) - len(shown)}", "#3A3436"))
        self.setFixedSize(self.SIZE + self.STEP * max(0, len(self.marks) - 1), self.SIZE)
        self.setAccessibleName(f"{len(people)} {'person' if len(people) == 1 else 'people'}")

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        for place, (letter, tone) in enumerate(self.marks):
            box = QRectF(place * self.STEP, 0, self.SIZE, self.SIZE)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(SURFACES["card"]))
            painter.drawEllipse(box)
            painter.setBrush(QColor(tone))
            painter.drawEllipse(box.adjusted(2, 2, -2, -2))
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, letter)


class PictureChoice(PictureButton):
    """A way on as a picture: the ``scene`` drawn for it, or its sign in a ring on the card's ground (always for None),
    its word, and in the corner a short ``note`` on what it is. ``first``: the page's crimson one."""

    FOOT = 34

    def __init__(self, words, glyph, scene, run, note="", first=False, height=132, tip=""):
        super().__init__(words)
        self.glyph, self.note, self.first = glyph, note, first
        self.art, self.scene = own_scene(self, scene), scene
        self.height_ = height
        self.setFixedHeight(height)
        self.setToolTip(plain_tip(tip))
        self.clicked.connect(lambda _checked=False: run())

    def sizeHint(self):   # noqa: N802
        return QSize(96, self.height_)

    def paint_picture(self, painter, box):
        over = self.isEnabled() and self.underMouse()
        if self.art is not None:   # the picture itself says it: no sign on it
            self.art.draw(painter, box)
            if over:
                painter.fillRect(box, QColor(255, 255, 255, 12))
            foot = QLinearGradient(0, box.height() - 56, 0, box.height())   # the word is read on any picture
            foot.setColorAt(0, QColor(12, 9, 10, 0))
            foot.setColorAt(1, QColor(12, 9, 10, 190))
            painter.fillRect(box, foot)
        else:
            if self.scene:
                dusk(painter, box)
            else:
                painter.fillRect(box, QColor(SURFACES["step" if over else "card"]))
            draw_sign(painter, box.adjusted(0, 6, 0, 6 - self.FOOT), self.glyph, 52 if self.scene else 46, self.first)
        if self.note:
            font = QFont(self.font())
            font.setPixelSize(12)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            pill = QRectF(12, 12, QFontMetrics(font).horizontalAdvance(self.note) + 20, 24)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(12, 9, 10, 185))
            painter.drawRoundedRect(pill, 12, 12)
            painter.setPen(QColor(COLORS["text"]))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, self.note)


class CrewPicture(ScenePicture):
    """A crew's picture: the map of a world they share, or the crews' own one while they share none."""

    def __init__(self, place="", width=124, height=70):
        super().__init__("crew-none", "Users", height, "all")
        self.setFixedWidth(width)
        if place:
            self.set_map(place)

    def set_scene(self, key, glyph):
        super().set_scene(key, glyph)
        self.place = ""


# Even columns -----------------------------------------------------------------------------------------------------
class _Even(_Lines):
    """As many equal columns as ``least`` px each allow; a last line that isn't full keeps their width."""

    def __init__(self, parent, least, most, gap):
        super().__init__(parent, (1,), (), 0)
        self.least, self.most, self.gap = least, most, gap

    def columns(self, width):
        return max(1, min(self.most, (width + self.gap) // (self.least + self.gap)))

    def boxes(self, rect):
        from .parts import put_away
        items = [item for item in self.items if not put_away(item.widget())]
        columns, found, y = self.columns(rect.width()), [], rect.y()
        room = rect.width() - self.gap * (columns - 1)
        for first in range(0, len(items), columns):
            line = items[first:first + columns]
            tall = max(max(i.sizeHint().height(), i.minimumSize().height()) for i in line)
            for place, item in enumerate(line):
                left, right = room * place // columns, room * (place + 1) // columns
                found.append((item, QRect(rect.x() + left + self.gap * place, y, right - left, tall)))
            y += tall + self.gap
        return found, max(0, y - self.gap - rect.y())


class EvenTiles(QWidget):
    def __init__(self, tiles=(), least=270, most=4, gap=GAP):
        super().__init__()
        self.lines = _Even(self, least, most, gap)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        for tile in tiles:
            self.add(tile)

    def add(self, tile):
        self.lines.addWidget(tile)
