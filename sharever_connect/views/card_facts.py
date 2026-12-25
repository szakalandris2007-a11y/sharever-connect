"""What a Worlds card says beside its name and button (0.5.6): one line under the name, and up to two facts on the
map's picture, where the newest save is and whether this PC has the mods. Every card is the same size, whatever goes
on in its world (the owner, 25 Dec); the world's page has the rest."""

import logging

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..components import TONES, Emblem, icon_pixmap, repolish
from ..painting import ends_painters
from . import card_words
from .parts import FitLine

log = logging.getLogger(__name__)

# What the one line says: the last of these the world has something for.
INFO, WHY, NOW, NOTE, LEAVING = range(5)   # how it plays; why it can't start; what goes on; a problem; leaving it

FACT_HEIGHT, FACT_GAP = 20, 4   # two of them are as tall as the world's picture beside them
GLYPH = 12
GROUND, EDGE, WORDS = "#CC0E0A0B", "#1FFFFFFF", "#F4F0F1"   # dark enough for the words over any picture


def ways(words):
    """A text, or the ways to say it (the longest first), as a tuple of the ways; () for nothing to say."""
    return tuple(filter(None, (words,) if isinstance(words, str) else words or ()))


class CardLine(FitLine):
    """The one line under a card's name: the most important thing said of its world, the same height for all and never
    cut (card_words)."""

    def __init__(self):
        super().__init__("small")
        self.setProperty("elides", True)
        self.said = {}

    def sizeHint(self):   # noqa: N802
        return QSize(super().sizeHint().width(), self.fontMetrics().height())

    def minimumSizeHint(self):   # noqa: N802
        return QSize(0, self.fontMetrics().height())

    def put(self, rank, words, role="small"):
        """``words``: a text or the ways to say it, or a callable that gives them each time the line is looked at."""
        self.said[rank] = (words, role)
        self.refresh()

    def refresh(self):
        said, role = (), "small"
        for rank in sorted(self.said, reverse=True):
            words, role = self.said[rank]
            said = ways(words() if callable(words) else words)
            if said:
                break
        if role != self.property("role"):
            self.setProperty("role", role)
            repolish(self)
        self.say(*said)


class BandFact(QWidget):
    """A small dark pill on the picture: an icon and a few words."""

    def __init__(self, parent, glyph):
        super().__init__(parent)
        self.glyph, self.words, self.ways, self.tone = glyph, "", (), "neutral"   # words: the whole of it
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def type(self):
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Medium)
        return font

    def say(self, words, tone="neutral"):
        """``words``: a text or the ways to say it. True when it says something else now."""
        words = ways(words)
        if (words, tone) == (self.ways, self.tone):
            return False
        self.ways, self.tone, self.words = words, tone, words[0] if words else ""
        self.setAccessibleName(self.words)
        self.update()
        return True

    def fitting(self, room):
        """(the longest way to say it that fits ``room`` px, how wide it stands)."""
        metrics = QFontMetrics(self.type())
        for words in self.ways or ("",):
            width = 8 + GLYPH + 6 + metrics.horizontalAdvance(words) + 1 + 10
            if width <= room:
                break
        return words, min(width, room)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(EDGE), 1))
        painter.setBrush(QColor(GROUND))
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        tint = WORDS if self.tone == "neutral" else TONES[self.tone]
        painter.drawPixmap(QRect(8, (self.height() - GLYPH) // 2, GLYPH, GLYPH),
                           icon_pixmap(self.glyph, tint, GLYPH))
        painter.setPen(QColor(WORDS))
        painter.setFont(self.type())
        left = 8 + GLYPH + 6
        room = QRect(left, 0, self.width() - left - 9, self.height())
        painter.drawText(room, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         painter.fontMetrics().elidedText(self.fitting(self.width())[0], Qt.TextElideMode.ElideRight,
                                                          room.width()))


class StatePlace(QObject):
    """Keeps a card's state pill ("Running") in the top right corner of its picture, whatever it says."""

    EDGE = 12

    def __init__(self, card, band, pill):
        super().__init__(card)
        self.band, self.pill = band, pill
        pill.setParent(card)
        pill.show()
        band.installEventFilter(self)
        pill.installEventFilter(self)

    def eventFilter(self, watched, event):   # noqa: N802
        if event.type() in ((QEvent.Type.Resize, QEvent.Type.Move) if watched is self.band else
                            (QEvent.Type.LayoutRequest, QEvent.Type.Show)):
            self.place()
        return False

    def place(self):
        box, wanted = self.band.geometry(), self.pill.sizeHint()
        width = min(wanted.width(), max(0, box.width() - 2 * self.EDGE))
        self.pill.setGeometry(box.right() + 1 - self.EDGE - width, box.y() + self.EDGE, width, wanted.height())
        self.pill.raise_()


class BandFacts(QWidget):
    """The facts on a card's picture, to the right of the world's own picture: the save above, the mods under it, on
    every card. ``save`` and ``mods`` give (words or the ways to say them, tone) each time they are asked, "" for
    nothing to say."""

    def __init__(self, card, band, save, mods):
        super().__init__(card)
        self.band, self.reads = band, (save, mods)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.facts = BandFact(self, "Save"), BandFact(self, "Puzzle")
        band.installEventFilter(self)
        self.refresh()

    def eventFilter(self, _watched, event):   # noqa: N802
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self.place()
        return False

    def refresh(self):
        """New words in place; nothing else on the card moves."""
        new = False
        for fact, read in zip(self.facts, self.reads):
            try:
                words, tone = read()
            except Exception:   # noqa: BLE001 - a copy being written right now: it keeps what it said
                log.debug("A card's fact couldn’t be read", exc_info=True)
                continue
            new = fact.say(words, tone) or new
        if new:
            self.place()

    def said(self):
        return tuple(fact.words for fact in self.facts if fact.words)

    def place(self):
        """At the picture's foot, level with the world's own picture there."""
        side, left = Emblem.BAND_EMBLEM, 14 + Emblem.BAND_EMBLEM + 10
        box = self.band.geometry()
        self.setGeometry(box.x() + left, box.y() + box.height() - 12 - side, max(0, box.width() - left - 14), side)
        shown = [fact for fact in self.facts if fact.words]
        top = (side - len(shown) * FACT_HEIGHT - max(0, len(shown) - 1) * FACT_GAP + 1) // 2
        for fact in self.facts:
            fact.setVisible(fact in shown)
        for fact in shown:
            fact.setGeometry(0, top, fact.fitting(self.width())[1], FACT_HEIGHT)
            top += FACT_HEIGHT + FACT_GAP
        self.raise_()


def percent(job):
    """" · 45%", or "" while its size isn't known."""
    done = getattr(job, "fraction", None)
    return f" · {round(done * 100)}%" if isinstance(done, (int, float)) else ""


def mods_fact(ctx, world_id, world, hosted=False, count=None):
    """(the ways to say it, tone) about a world's mods: how many it has (``count``, None while that isn't known) and
    whether this PC has them. ``hosted``: this PC runs it, so the server's own mods count too."""
    words, tone = ("", "neutral") if count == 0 else on_this_pc(ctx, world_id, world, hosted)
    return card_words.mods(words, count), tone


def on_this_pc(ctx, world_id, world, hosted=False):
    """(words, tone) about a world's mods on this PC, or ("", "neutral") while that isn't known."""
    from . import mods_ready
    from .mods import through_steam
    model = getattr(ctx, "client_mods", None)
    if model is None or not world_id:
        return "", "neutral"
    if hosted:
        server = model.server(world_id)
        if server is not None and server.job is not None:
            return f"Getting the server’s mods{percent(server.job)}", "accent"
        if server is not None and server.error:
            return "The server’s mods stopped", "warning"
    sync = getattr(model, "sync", None)
    if sync is None:
        mods = model.world(world_id)
        if mods is None or not mods.states:
            return "", "neutral"
        if mods.job is not None:
            return f"Getting mods{percent(mods.job)}", "accent"
        return ("Mods ready", "neutral") if mods.ready else (f"{mods_ready.count_text(len(mods.needed))} to get",
                                                             "accent")
    ready = sync.readiness(world_id, world)
    if ready is None:
        return "", "neutral"
    if ready.kind == mods_ready.GETTING:
        return f"Getting mods{percent(ready.job)}", "accent"
    short = None
    if through_steam(model):
        short = mods_ready.short_words(ready, bool(getattr(getattr(ctx, "hosting", None), "ark_client_open", False)))
    words, tone = (short[0], None) if short is not None else mods_ready.card_words(ready, world)[:2]
    if tone is None:
        tone = "neutral" if ready.kind in mods_ready.CALM else (
            "warning" if ready.kind == mods_ready.RESTARTS else "accent")
    return words, "neutral" if tone == "success" else tone   # green is for a world that runs
