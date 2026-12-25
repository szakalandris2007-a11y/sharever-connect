"""What a notification looks like in the bell and in a toast (0.5.6): the friend's face, the world's map picture, or a
sign for its kind; a small badge in the corner says whether it went well."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..components import COLORS, icon_pixmap
from ..painting import ends_painters
from .common import WORLDS

SIZE = 44
# These are about the world this PC runs, also when they only say "Your world".
OWN_WORLD = ("ready", "players", "saved", "saving", "save_failed", "stop_failed", "crashed", "respawn", "crew_joined",
             "crew_left", "ark_admin", "safe_to_shutdown", "idle_warning")
SIGNS = {"crew_joined": "users", "crew_left": "users", "players": "users", "network_problem": "globe",
         "network_ok": "globe", "relay": "globe", "files_ready": "pkg", "files_failed": "pkg",
         "files_moved": "pkg", "copy_received": "save", "copy_failed": "save", "handover_done": "save",
         "handover_received": "save", "handover_failed": "save", "join_ended": "game", "attention": "Alert",
         "lock_waiting": "clock"}
TONES = {"success": ("Check", "success"), "warning": ("Alert", "warning"), "error": ("Alert", "error")}


def world_named(window, words):
    """The map of the world whose name is in ``words`` (the longest one), or None."""
    from .state import map_name
    try:
        view = window.views[WORLDS]
        worlds = [(str(w.get("name") or ""), w.get("mapId") or w.get("map")) for w in view.web.worlds or ()]
        worlds += [(row.world.title, row.world.map) for row in view.rows_by_key().values()
                   if getattr(row, "world", None) is not None]
    except (AttributeError, IndexError, KeyError, TypeError):   # no Worlds list yet
        return None
    found = max((w for w in worlds if len(w[0]) > 2 and w[0] in words), key=lambda w: len(w[0]), default=None)
    return map_name(found[1] or "") if found else None


def picture_for(window, title, body="", kind=""):
    """("map", the map's name) for a notification about a world, else None. Asked when it comes, so it keeps it."""
    place = world_named(window, f"{title}\n{body}")
    if place is None and kind in OWN_WORLD:
        from .state import map_name
        shown = getattr(getattr(getattr(window, "ctx", None), "view", None), "world_map", None)
        key = shown() if callable(shown) else None
        place = map_name(key) if isinstance(key, str) and key else None
    return None if place is None else ("map", place)


def face_of(tile):
    """An Avatar as a notification keeps it."""
    return ("face", tile.letter, tile.tone) if hasattr(tile, "letter") else None


class NotePicture(QWidget):
    """``picture``: ("map", name), ("face", letter, colour) or None (then the sign of its ``kind``)."""

    def __init__(self, picture, tone="info", kind="", size=SIZE):
        super().__init__()
        self.picture, self.tone, self.kind, self.art = picture, tone, kind, None
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        if picture and picture[0] == "map":
            from ..map_art import card_key
            from ..map_tiles import _Picture
            self.art = _Picture(self, "card", card_key(picture[1]))

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        badge = TONES.get(self.tone)
        box = QRectF(self.rect()).adjusted(0, 0, -4, -4)   # the badge hangs over the corner
        painter.setPen(Qt.PenStyle.NoPen)
        if self.picture and self.picture[0] == "face":
            painter.setBrush(QColor(self.picture[2]))
            painter.drawEllipse(box)
            font = QFont(self.font())
            font.setPixelSize(round(box.height() * 0.42))
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self.picture[1])
        elif self.art is not None:
            shape = QPainterPath()
            shape.addRoundedRect(box, 10, 10)
            painter.save()
            painter.setClipPath(shape)
            # The card's picture is wide: its middle fills the square.
            wide = box.height() * 16 / 9
            self.art.draw(painter, QRectF(box.center().x() - wide / 2, box.y(), wide, box.height()))
            painter.restore()
            painter.setPen(QPen(QColor(255, 255, 255, 30), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(shape)
        else:
            sign, tint = SIGNS.get(self.kind), {"warning": "warning", "error": "error", "success": "success"}
            if sign is None:   # nothing more to say than how it went: that is the picture
                sign, badge = (badge[0] if badge else "Bell"), None
            colour = QColor(COLORS[tint.get(self.tone, "accentHighlight")])
            ground = QColor(colour)
            ground.setAlpha(34)
            painter.setBrush(ground)
            painter.drawRoundedRect(box, 11, 11)
            painter.drawPixmap(box.center() - QPointF(10, 10), icon_pixmap(sign, colour.name(), 20))
        if badge:
            at = QPointF(self.width() - 9.0, self.height() - 9.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#171415"))
            painter.drawEllipse(at, 9, 9)
            painter.setBrush(QColor(COLORS[badge[1]]))
            painter.drawEllipse(at, 7, 7)
            painter.drawPixmap(at - QPointF(5, 5), icon_pixmap(badge[0], "#0B0809", 10))
