"""The parts every redesigned page is made of (0.5.6). A page takes them from here, so the same thing looks the same
everywhere:

    TabHead("8 saves", why, more)            the line a page or tab starts with: a fact, its "?", at most two buttons
    tile("Saved", "save", "Saved 14:05", "8 on this PC", run, mark=Dial("save"))   one fact; pressed, it opens its place
    Tiles((a, b, c), rows=(3,), narrow=(2, 1))   tiles in lines of equal height, the last line always full
    Dial("Users"), .set_share(0.4)           a picture in a ring that fills
    PictureRow("Lock", "Server password", "On", change, why=why)   a picture, a name, one line, its controls
    FitLine("small"), .say("long words", "shorter", "short")       the longest words that fit; never cut in the middle
    PictureButton                            a button that is a picture: give it paint_picture(painter, box)
    components.FoldCard("Info", "Technical details", "Map, ports, log", rows=[...])   what is needed rarely

One title size on a page (TabHead), names inside cards are "row-heading" or "row-title", explanations sit behind the
"?", buttons take no focus, and nothing on a page moves after it opened: change words with say(), don't rebuild."""

from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QLayout, QSizePolicy, QVBoxLayout, QWidget

from ..components import COLORS, IconTile, OneLine, SpillRow, hinted, icon, icon_pixmap, label
from ..painting import ends_painters

GAP = 16             # px between cards, tiles and a head and what follows it
DIAL = 46
MARK = 36            # px of a row's picture, an avatar's size
FULL = 0.85          # a share from here on is amber on a Dial that warns
ONE_ROW = 800        # px from which Tiles stand in ``rows``


# Words ------------------------------------------------------------------------------------------------------------
class FitLine(OneLine):
    """One line that says the longest of its words that fits, instead of cutting them with "…". The first ones are what it
    means: they are its text(), and its tooltip while shorter ones stand there."""

    def __init__(self, role="small", *words):
        self.words = ("",)
        super().__init__("", role)
        if words:
            self.say(*words)

    def say(self, *words):
        words = tuple(dict.fromkeys(words)) or ("",)
        if words != self.words:
            self.words = words
            self.setText(words[0])
            self.update()

    def setText(self, text):   # noqa: N802 - Qt's name
        if text != self.words[0]:
            self.words = (text,)
        super().setText(text)

    def shown_text(self):
        room, metrics = max(0, self.contentsRect().width()), self.fontMetrics()
        for words in self.words:
            if metrics.horizontalAdvance(words) <= room:
                return words
        return metrics.elidedText(self.words[-1], Qt.TextElideMode.ElideRight, room)


class TabHead(QWidget):
    """The line a tab starts with: ``title`` (a fact: "8 saves"), its "?", a quiet second fact, and the controls at the
    right; in a narrow window they go under it."""

    HEIGHT = 38

    def __init__(self, title, why="", *controls, fact=""):
        super().__init__()
        self.title = hinted(title, why, "panel-title")
        self.fact = label(fact, "small")
        self.fact.setVisible(bool(fact))
        words = QWidget()
        line = QHBoxLayout(words)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        line.addWidget(self.title, 0, Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(self.fact, 1, Qt.AlignmentFlag.AlignVCenter)
        line.addStretch(1)
        words.setMinimumHeight(self.HEIGHT)
        self.line = SpillRow(self, spacing=8, room=lambda: words.sizeHint().width())
        self.line.addWidget(words)
        self.controls = ()
        for control in controls:
            self.add(control)
        self.setAccessibleName(title)

    def add(self, control):
        control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.controls += (control,)
        self.line.addWidget(control)
        return control

    def say(self, title, fact=""):
        if title != self.title.text():
            self.title.setText(title)
            self.setAccessibleName(title)
        if fact != self.fact.text():
            self.fact.setText(fact)
            self.fact.setVisible(bool(fact))
        self.line.invalidate()


# Tiles ------------------------------------------------------------------------------------------------------------
class Dial(QWidget):
    """A picture with a ring around it, filled as far as ``share`` (0 to 1; None: only the empty ring). ``warns``: from
    FULL on it is amber."""

    def __init__(self, glyph, warns=False):
        super().__init__()
        self.glyph, self.warns, self.share = glyph, warns, None
        self.setFixedSize(DIAL, DIAL)

    def set_icon(self, glyph):
        if glyph != self.glyph:
            self.glyph = glyph
            self.update()

    def set_share(self, share):
        share = None if share is None else max(0.0, min(1.0, share))
        if share != self.share:
            self.share = share
            self.update()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5)
        painter.setPen(QPen(QColor(255, 255, 255, 26), 4))
        painter.drawEllipse(box)
        if self.share:
            tone = COLORS["warning"] if self.warns and self.share > FULL else COLORS["accentHighlight"]
            painter.setPen(QPen(QColor(tone), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(box, 90 * 16, round(-360 * 16 * self.share))
        painter.drawPixmap(QPointF((DIAL - 18) / 2, (DIAL - 18) / 2), icon_pixmap(self.glyph, "accentHighlight", 18))


def _ways(words):
    """The ways to say something: ``words`` is one of them or several."""
    return (words,) if isinstance(words, str) else tuple(words)


def tile(name, glyph, value, line, run=None, hint="", mark=None, end=None):
    """One tile: a picture (``glyph``, or ``mark``: a Dial), a bold fact and a quiet line. With ``run`` the whole of it is
    a button, called with the tile. ``name`` is what it is about, for a screen reader. ``end``: a widget before the
    arrow. ``value`` and ``line`` may be several, the longest that fits is shown."""
    from .worlds import FactTile
    frame = FactTile(run, hint)
    edge = 0 if run is None else 1   # a plain card's border is outside its margins, a button paints its own
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(18 + edge, 16 + edge, 16 + edge, 16 + edge)
    layout.setSpacing(14)
    frame.glyph = mark if mark is not None else IconTile(glyph, 44)
    layout.addWidget(frame.glyph, 0, Qt.AlignmentFlag.AlignVCenter)
    words = QVBoxLayout()
    words.setSpacing(2)
    words.addStretch(1)
    frame.value = FitLine("row-heading", *_ways(value))
    frame.value.setProperty("quickFact", name)
    frame.value.setProperty("elides", True)
    frame.value.setAccessibleName(f"{name}: {frame.value.text()}")
    frame.line = FitLine("small", *_ways(line))
    frame.line.setProperty("elides", True)
    frame.line.setVisible(bool(frame.line.text()))
    words.addWidget(frame.value)
    words.addWidget(frame.line)
    words.addStretch(1)
    layout.addLayout(words, 1)
    frame.end = end
    if end is not None:
        layout.addWidget(end, 0, Qt.AlignmentFlag.AlignVCenter)
    if run is not None:
        arrow = label("", "small")
        arrow.setPixmap(icon("Chevron", "secondary", 16).pixmap(16, 16))
        layout.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        frame.setAccessibleName(frame.value.accessibleName())
        for child in frame.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   # the tile takes the click
    return frame


def say(frame, value=None, line=None):
    """New words on a tile, in place."""
    if value is not None and _ways(value) != frame.value.words:
        frame.value.say(*_ways(value))
        frame.value.setAccessibleName(f"{frame.value.property('quickFact')}: {frame.value.text()}")
        if frame.run is not None:
            frame.setAccessibleName(frame.value.accessibleName())
    if line is not None:
        frame.line.say(*_ways(line))
        frame.line.setVisible(bool(frame.line.text()))


def put_away(widget):
    """Hidden on purpose; a widget that isn't on screen yet is "hidden" too."""
    return widget.isHidden() and widget.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide)


class _Lines(QLayout):
    """The lines of Tiles: every tile of a line equally wide, every line equally tall."""

    def __init__(self, parent, rows, narrow, turn):
        super().__init__(parent)
        self.items, self.rows, self.narrow, self.turn = [], rows, narrow or rows, turn
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):   # noqa: N802
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, index):   # noqa: N802
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index):   # noqa: N802
        return self.items.pop(index) if 0 <= index < len(self.items) else None

    def expandingDirections(self):   # noqa: N802
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self):   # noqa: N802
        return True

    def shape(self, width):
        return self.rows if width >= self.turn else self.narrow

    def boxes(self, rect):
        """[(item, its place)] in ``rect``, and the height all of them take."""
        items = [item for item in self.items if not put_away(item.widget())]
        tall = max((max(item.sizeHint().height(), item.minimumSize().height()) for item in items), default=0)
        found, y, counts = [], rect.y(), iter(self.shape(rect.width()))
        while items:
            line = items[:next(counts, 1)]
            items = items[len(line):]
            room = rect.width() - GAP * (len(line) - 1)
            for place, item in enumerate(line):
                left, right = room * place // len(line), room * (place + 1) // len(line)
                found.append((item, QRect(rect.x() + left + GAP * place, y, right - left, tall)))
            y += tall + GAP
        return found, max(0, y - GAP - rect.y())

    def heightForWidth(self, width):   # noqa: N802
        return self.boxes(QRect(0, 0, width, 0))[1]

    def minimumSize(self):   # noqa: N802
        return QSize(max((item.minimumSize().width() for item in self.items), default=0), 0)

    def sizeHint(self):   # noqa: N802
        return QSize(self.turn, self.heightForWidth(self.turn))

    def setGeometry(self, rect):   # noqa: N802
        super().setGeometry(rect)
        for item, box in self.boxes(rect)[0]:
            item.setGeometry(box)


class Tiles(QWidget):
    """Tiles in lines filled from side to side, all equally tall. ``rows``: how many stand in each line, ``narrow``: the
    same under ``turn`` px. (2, 3) with five tiles: two wide ones, three under them. A hidden tile leaves no hole."""

    def __init__(self, tiles, rows, narrow=(), turn=ONE_ROW):
        super().__init__()
        self.tiles = tuple(tiles)
        self.lines = _Lines(self, tuple(rows), tuple(narrow), turn)
        for frame in self.tiles:
            self.lines.addWidget(frame)

    @property
    def shape(self):
        return self.lines.shape(self.width())


# Rows -------------------------------------------------------------------------------------------------------------
def face(name, ref=None):
    """The avatar of somebody known only by name; ``ref`` (a Steam ID, else the name) keeps their colour the same."""
    from .friends import Avatar
    return Avatar(SimpleNamespace(name=name, handle="", user_id=ref or name, presence=None), MARK)


class PictureRow(QWidget):
    """A row inside a card: a picture (a glyph's name, or a widget such as an Avatar), a name with its "?", one line under
    it, and its controls at the right."""

    def __init__(self, mark, title, line="", *controls, why="", margins=(0, 12, 0, 12)):
        super().__init__()
        across = QHBoxLayout(self)
        across.setContentsMargins(*margins)
        across.setSpacing(14)
        self.mark = IconTile(mark, MARK) if isinstance(mark, str) else mark
        across.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)
        words = self.words = QVBoxLayout()
        words.setSpacing(2)
        words.addStretch(1)
        self.title = hinted(title, why, "row-title") if why else OneLine(title, "row-title")
        words.addWidget(self.title)
        self.line = FitLine("small", *((line,) if isinstance(line, str) else line))
        self.line.setVisible(bool(self.line.text()))
        words.addWidget(self.line)
        words.addStretch(1)
        across.addLayout(words, 1)
        for control in controls:
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            across.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        self.controls = controls

    def say(self, *line):
        self.line.say(*line)
        self.line.setVisible(bool(self.line.text()))


# Buttons that are pictures ----------------------------------------------------------------------------------------
class PictureButton(QAbstractButton):
    """A button that is a picture with its word on it. A subclass paints the picture in ``paint_picture(painter, box)``;
    the rounded corners, the word, the lighter edge under the mouse and the dimmed look while it is off are done here."""

    HEIGHT, RADIUS = 74, 12
    FOOT = 24   # px from the word's top to the lower edge; a tall picture takes more
    pop_kind = ""   # never grows (pop.kind_of): a lighter edge instead

    def __init__(self, name):
        super().__init__()
        self.setText(name)
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self):   # noqa: N802
        return QSize(96, self.HEIGHT)

    def minimumSizeHint(self):   # noqa: N802
        return QSize(62, self.HEIGHT)

    def enterEvent(self, event):   # noqa: N802
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):   # noqa: N802
        super().leaveEvent(event)
        self.update()

    def paint_picture(self, painter, box):
        """The picture; the painter is clipped to the button's round corners."""

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(1.0 if self.isEnabled() else 0.4)
        box = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), self.RADIUS, self.RADIUS)
        painter.setClipPath(shape)
        painter.setPen(Qt.PenStyle.NoPen)
        self.paint_picture(painter, box)
        font = QFont(self.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(QRectF(4, box.height() - self.FOOT, box.width() - 8, 20), Qt.AlignmentFlag.AlignCenter, self.text())
        painter.setClipping(False)
        if self.isDown() and self.isEnabled():
            painter.fillPath(shape, QColor(0, 0, 0, 60))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        chosen = self.isCheckable() and self.isChecked()
        painter.setPen(QPen(QColor(COLORS["accentHighlight"]) if chosen else
                            QColor(255, 255, 255, 110 if self.isEnabled() and self.underMouse() else 30),
                            2 if chosen else 1))
        painter.drawPath(shape)
