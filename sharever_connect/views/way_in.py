"""Joining a friend's world, in pictures (0.5.6): where the join is, and what to press in ARK, in order. ARK can't be
told from outside which world to open, so the last presses are the player's."""
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..ark_join import JoinStage
from ..components import COLORS, ends_painters, icon_pixmap, plain_tip
from .step_track import StepTrack

PLACES = (("Connect", "link"), ("Pick it in ARK", "pointer"), ("Play", "game"))
CONNECT, PICK, PLAY = range(3)
PRESS_GLYPHS = {"Main menu": "home", "Join ARK": "game", "Session Filter: LAN": "users", "Refresh": "refresh"}
WORLD = object()   # stands for the world's name in ARK's list
PRESSES = {JoinStage.IN_GAME: ("Join ARK", WORLD), JoinStage.STEAM_STARTING: ("Join ARK", WORLD),
           JoinStage.STILL_LOADING: ("Join ARK", WORLD),
           JoinStage.IN_OPEN_ARK: ("Main menu", "Join ARK", "Session Filter: LAN", "Refresh", WORLD)}
WAITS = {JoinStage.IN_GAME: "ARK can load for a few minutes the first time. It hasn’t frozen.",
         JoinStage.STEAM_STARTING: "Steam starts first. On a slower PC that can take a few minutes. It hasn’t frozen.",
         JoinStage.STILL_LOADING: "ARK is still loading. With many mods or a slower PC it can take 10 minutes or more.",
         JoinStage.IN_OPEN_ARK: "ARK is already open."}


def presses(stage, target):
    """What to press in ARK, in order; () when there is nothing to press now."""
    if target is None:
        return ()
    return tuple(target.listed_name if word is WORLD else word for word in PRESSES.get(stage, ()))


class PressKey(QWidget):
    """One thing to press in ARK: its number, its picture and the word ARK shows on it. It only looks like a key; it is
    pressed in the game."""

    TALL, WIDEST = 52, 330

    def __init__(self, number, word):
        super().__init__()
        self.number, self.word = number, word
        self.glyph = PRESS_GLYPHS.get(word, "globe")
        self.lettering = QFont(self.font())
        self.lettering.setPixelSize(14)
        self.lettering.setWeight(QFont.Weight.DemiBold)
        needed = round(QFontMetricsF(self.lettering).horizontalAdvance(word)) + 84
        self.setFixedSize(min(self.WIDEST, needed), self.TALL)
        self.setToolTip(plain_tip(word) if needed > self.WIDEST else "")
        self.setAccessibleName(f"{number}. {word}")

    def sizeHint(self):   # noqa: N802
        return QSize(self.width(), self.TALL)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(COLORS["border"]), 1))
        painter.setBrush(QColor(COLORS["hover"]))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["accent"]))
        middle = self.TALL / 2
        painter.drawEllipse(QRectF(13, middle - 11, 22, 22))
        font = QFont(self.lettering)
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(QRectF(13, middle - 11, 22, 22), Qt.AlignmentFlag.AlignCenter, str(self.number))
        glyph = icon_pixmap(self.glyph, "secondary", 18)
        painter.drawPixmap(QRectF(44, middle - 9, 18, 18), glyph, QRectF(glyph.rect()))
        painter.setFont(self.lettering)
        painter.setPen(QColor(COLORS["text"]))
        room = self.width() - 70 - 12
        painter.drawText(QRectF(70, 0, room + 4, self.TALL), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         QFontMetricsF(self.lettering).elidedText(self.word, Qt.TextElideMode.ElideRight, room + 2))


class PressLine(QWidget):
    """"1 Join ARK, 2 Ragnarok": the presses as numbered keys, on as many lines as needed."""

    def __init__(self):
        super().__init__()
        from .mods_doctor import FlowLayout
        self.row = FlowLayout(8)
        self.setLayout(self.row)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.shown = ()

    def text(self):
        return " › ".join(self.shown)

    def show_presses(self, words):
        if words == self.shown:
            return
        self.shown = tuple(words)
        while self.row.count():
            gone = self.row.takeAt(0).widget()
            gone.hide()
            gone.deleteLater()
        for index, word in enumerate(words):
            self.row.addWidget(PressKey(index + 1, word))
        self.setAccessibleName("In ARK, press: " + ", then ".join(words) if words else "")
        self.setVisible(bool(words))
        self.updateGeometry()


class WayIn(QWidget):
    """The three steps of a join and the presses in ARK. Gone once the player is in. ``wait_words`` is the one line about
    the wait, for the card's own line above."""

    wait_words = ""

    def __init__(self):
        super().__init__()
        from PySide6.QtWidgets import QVBoxLayout
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        self.track = StepTrack(PLACES)
        column.addWidget(self.track)
        self.presses = PressLine()
        self.presses.hide()
        column.addWidget(self.presses)

    def show_stage(self, stage, target, failed=False):
        words = presses(stage, target)
        at = PICK if words else CONNECT
        self.track.show_at(at, "error" if failed else "warning", "Didn’t work" if failed else "Now")
        self.presses.show_presses(words)
        self.wait_words = WAITS.get(stage, "") if words else ""
