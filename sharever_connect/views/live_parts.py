"""What a running world's Live tab is made of (0.5.6): three tiles that say how it goes, and the pictures its controls
are pressed on. Every fact stands once on the page; what is needed rarely sits in a fold (hosting.HostingView)."""

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QLinearGradient, QPainterPath

from .parts import Dial, PictureButton, Tiles, say, tile
from .state import GIB, size_text


def spent(seconds):
    """How long something has been going: "less than a minute", "45 min", "2 h 10 min", "3 days"."""
    minutes = max(0, int(seconds // 60))
    if minutes < 1:
        return "less than a minute"
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    if hours >= 48:
        return f"{hours // 24} days"
    return f"{hours} h {rest} min" if rest else f"{hours} h"


class Glance(Tiles):
    """Who plays, when it was saved and what it takes of this PC, each one press from where that is looked after."""

    def __init__(self, people=(None, ""), saves=(None, ""), pc=(None, "")):
        self.players = tile("Players", None, "Players", "", *people, mark=Dial("Users"))
        self.saved = tile("Saved", None, "Saves", "", *saves, mark=Dial("Save"))
        self.pc = tile("This PC", None, "This PC", "", *pc, mark=Dial("Hosting", warns=True))
        super().__init__((self.players, self.saved, self.pc), (3,), (2, 1))

    def show_players(self, count, limit):
        say(self.players, "Players" if count is None else "Nobody playing" if not count else
            f"{count} of {limit} playing" if limit else f"{count} playing")
        self.players.glyph.set_share(count / limit if count and limit else None)

    def show_saved(self, words):
        say(self.saved, words)

    def show_pc(self, memory, total):
        """The memory it takes; ``memory`` and ``total`` in bytes, None where it isn't measured."""
        known = memory is not None
        say(self.pc, f"{memory / GIB:.1f} of {total / GIB:.0f} GB memory" if known and total else
            f"{size_text(memory)} memory" if known else "Memory")
        self.pc.glyph.set_share(memory / total if known and total else None)


# Time of day ------------------------------------------------------------------------------------------------------
# name, the time it sets, the sky from top to bottom, and where the sun stands (None: the moon)
SKIES = (("Morning", "07:00", ("#341923", "#8E3A30", "#E08B55"), (0.24, 0.60)),
         ("Noon", "12:00", ("#8A3327", "#C9653A", "#F0AE6C"), (0.50, 0.26)),
         ("Evening", "20:00", ("#1C0D15", "#6E1423", "#CF2F2D"), (0.76, 0.62)),
         ("Night", "23:00", ("#07070B", "#120D16", "#22121B"), None))
STARS = ((0.16, 0.20), (0.30, 0.40), (0.44, 0.16), (0.86, 0.44), (0.60, 0.34), (0.10, 0.50))


class Sky(PictureButton):
    """A time of day as its own small picture: the sky then, hills and the word."""

    def __init__(self, name, time, colours, sun):
        super().__init__(name)
        self.time, self.colours, self.sun = time, colours, sun
        self.setAccessibleName(f"{name}, {time}")

    def paint_picture(self, painter, box):
        wide, tall = box.width(), box.height()
        sky = QLinearGradient(0, 0, 0, tall * 0.72)
        for at, colour in zip((0.0, 0.55, 1.0), self.colours):
            sky.setColorAt(at, QColor(colour))
        painter.fillRect(box, sky)
        if self.sun is None:
            painter.setBrush(QColor(255, 255, 255, 150))
            for x, y in STARS:
                painter.drawEllipse(QPointF(wide * x, tall * y), 0.9, 0.9)
            moon, bite = QPainterPath(), QPainterPath()
            moon.addEllipse(QPointF(wide * 0.72, tall * 0.28), 8, 8)
            bite.addEllipse(QPointF(wide * 0.72 + 4.5, tall * 0.28 - 3), 7.5, 7.5)
            painter.setBrush(QColor("#F2E4DE"))
            painter.drawPath(moon.subtracted(bite))
        else:
            centre = QPointF(wide * self.sun[0], tall * self.sun[1])
            painter.setBrush(QColor(255, 220, 170, 46))
            painter.drawEllipse(centre, 16, 16)
            painter.setBrush(QColor("#FFE2B4") if self.text() != "Evening" else QColor("#FF6A4D"))
            painter.drawEllipse(centre, 9, 9)
        for colour, points in (("#2A1216", ((0, 0.62), (0.22, 0.50), (0.46, 0.66), (0.70, 0.52), (1, 0.64))),
                               ("#120B0D", ((0, 0.70), (0.30, 0.64), (0.62, 0.72), (1, 0.62)))):
            hills = QPainterPath(QPointF(0, tall))
            for x, y in points:
                hills.lineTo(wide * x, tall * y)
            hills.lineTo(wide, tall)
            painter.setBrush(QColor(colour))
            painter.drawPath(hills)
