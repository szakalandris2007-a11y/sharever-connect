"""Something that takes a while (a start, a join, the server files), said in pictures (0.5.6): a Ring with the picture
of what happens now, which turns or fills, and a StepTrack, one bar for each step with its picture and one word under
it. The card around them (start_steps, network.VisitCard, hosting.PrepareCard) says the rest in one line."""
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..components import COLORS, TONES, Spinner, ends_painters, icon_pixmap, reduces_motion

RING, LINE = 60, 4                 # px: the ring and its line
BAR, NAME_GAP, NAME = 5, 9, 18     # px: a step's bar, the gap under it, the line of its picture and name
GAP = 6                            # px between two bars
SMALLEST = 58                      # px a step takes at least
GLYPH = 14


class Turning(Spinner):
    """The arc that goes round a Ring. It turns with the app's other spinners, and only repaints itself."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(parent.size())

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(TONES["warning"]), LINE, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        box = QRectF(self.rect()).adjusted(LINE, LINE, -LINE, -LINE)
        painter.drawArc(box, 90 * 16 if reduces_motion() else -Spinner.angle * 16, 100 * 16)


class Ring(QWidget):
    """The picture of what happens now. ``say(glyph, tone, share)``: "warning" is under way, and turns until ``share``
    (0 to 1) is known, then it fills and says the percent; "success" and "error" are whole; "neutral" stands still."""

    def __init__(self, glyph="Clock"):
        super().__init__()
        self.setFixedSize(RING, RING)
        self.glyph, self.tone, self.share = glyph, "neutral", None
        self.turning = Turning(self)
        self.turning.hide()

    def say(self, glyph, tone="neutral", share=None):
        share = None if share is None else max(0.0, min(1.0, share))
        if (glyph, tone, share) == (self.glyph, self.tone, self.share):
            return
        self.glyph, self.tone, self.share = glyph, tone, share
        self.turning.setVisible(tone == "warning" and share is None)
        self.update()

    def percent(self):
        return "" if self.share is None or self.tone != "warning" else f"{int(self.share * 100)}%"

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        box = QRectF(self.rect()).adjusted(LINE, LINE, -LINE, -LINE)
        tone = QColor(TONES.get(self.tone, COLORS["secondary"]))
        inside = QColor(tone if self.tone in ("success", "error") else COLORS["accent"])
        inside.setAlpha(36)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(inside)
        painter.drawEllipse(box.adjusted(LINE, LINE, -LINE, -LINE))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 26), LINE))
        painter.drawEllipse(box)
        share = 1.0 if self.tone in ("success", "error") else self.share
        if share:
            painter.setPen(QPen(tone, LINE, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(box, 90 * 16, round(-360 * 16 * share))
        if self.percent():
            font = QFont(self.font())
            font.setPixelSize(14)
            font.setWeight(QFont.Weight.Bold)
            painter.setFont(font)
            painter.setPen(QColor(COLORS["text"]))
            painter.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, self.percent())
            return
        color = self.tone if self.tone in ("success", "error") else "accentHighlight"
        glyph = icon_pixmap(self.glyph, color, 22)
        painter.drawPixmap(QRectF((RING - 22) / 2, (RING - 22) / 2, 22, 22), glyph, QRectF(glyph.rect()))


class Place:
    """One step: its short name, its picture, how it stands (a tone) and that in words."""

    def __init__(self, name, glyph):
        self.name, self.glyph = name, glyph
        self.tone, self.words = "neutral", ""

    def text(self):
        return self.words

    def set(self, tone, words):
        self.tone, self.words = tone, words


class StepTrack(QWidget):
    """The steps from left to right: red is done, amber is now, grey is still to come; where it failed stands in the
    error's colour, and what was done before it steps back."""

    def __init__(self, places):
        super().__init__()
        self.places = [Place(name, glyph) for name, glyph in places]
        self.share = None   # how much of the step under way is done, when that is known
        self.setFixedHeight(BAR + NAME_GAP + NAME)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self):   # noqa: N802
        return QSize(len(self.places) * 110, self.height())

    def minimumSizeHint(self):   # noqa: N802
        return QSize(len(self.places) * SMALLEST, self.height())

    def show_at(self, at, tone, words, done="Done"):
        """Everything before ``at`` is done, ``at`` stands as ``tone`` and ``words`` say, the rest is to come.
        ``done(index)`` may give a finished step's words."""
        for index, place in enumerate(self.places):
            if index < at:
                place.set("success", done(index) if callable(done) else done)
            elif index == at:
                place.set(tone, words)
            else:
                place.set("neutral", "")
        self.say()
        self.update()

    def set_share(self, share):
        if share != self.share:
            self.share = share
            self.update()

    def at(self):
        """The step under way, or None."""
        return next((index for index, place in enumerate(self.places) if place.tone == "warning"), None)

    def say(self):
        self.setAccessibleName(", ".join(f"{place.name}: {place.words}" for place in self.places if place.words))

    def bar(self, index):
        """Where step ``index``'s bar stands."""
        each = (self.width() + GAP) / len(self.places)
        return QRectF(each * index, 0, each - GAP, BAR)

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        failed = any(place.tone == "error" for place in self.places)
        for index, place in enumerate(self.places):
            box, now = self.bar(index), place.tone in ("warning", "error")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 26))
            painter.drawRoundedRect(box, BAR / 2, BAR / 2)
            fill = {"success": QColor(255, 255, 255, 90) if failed else QColor(COLORS["accentHighlight"]),
                    "warning": QColor(TONES["warning"]), "error": QColor(TONES["error"])}.get(place.tone)
            if fill is not None:
                if place.tone == "warning":
                    quiet = QColor(fill)
                    quiet.setAlpha(80)
                    painter.setBrush(quiet)
                    painter.drawRoundedRect(box, BAR / 2, BAR / 2)
                    if self.share is not None:   # an amount nobody knows is never drawn as a part
                        box = QRectF(box.x(), box.y(), max(BAR, box.width() * self.share), BAR)
                painter.setBrush(fill)
                painter.drawRoundedRect(box, BAR / 2, BAR / 2)
            self.paint_name(painter, index, place, now)

    def paint_name(self, painter, index, place, now):
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold if now else QFont.Weight.Normal)
        box, wide = self.bar(index), QFontMetricsF(font).horizontalAdvance(place.name)
        x, y = box.x() + 1, BAR + NAME_GAP
        if GLYPH + 6 + wide <= box.width():   # a narrow window keeps the word and leaves the picture out
            color = {"warning": "warning", "error": "error"}.get(place.tone, "secondary" if place.tone == "success"
                                                                 else "muted")
            glyph = icon_pixmap("Alert" if place.tone == "error" else place.glyph, color, GLYPH)
            painter.drawPixmap(QRectF(x, y + (NAME - GLYPH) / 2, GLYPH, GLYPH), glyph, QRectF(glyph.rect()))
            x += GLYPH + 6
        painter.setFont(font)
        painter.setPen(QColor(COLORS["text"] if now else COLORS["secondary"] if place.tone == "success"
                              else COLORS["muted"]))
        painter.drawText(QRectF(x, y, box.right() - x + GAP, NAME),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, place.name)


class Amount:
    """How much of the step under way is done, for the ring and the track together. "Hidden" while it isn't known."""

    def __init__(self, ring, track):
        self.ring, self.track, self.share = ring, track, None

    def set(self, done=None, total=None):
        self.share = max(0.0, min(1.0, (done or 0) / total)) if total else None
        self.track.set_share(self.share)

    def hide(self):
        self.set()

    def isHidden(self):   # noqa: N802 - as a widget says it
        return self.share is None

    def value(self):
        """In thousandths."""
        return round(1000 * (self.share or 0))
