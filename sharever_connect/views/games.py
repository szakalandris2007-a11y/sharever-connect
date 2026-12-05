"""Games: what you can host with Sharever now, and what's planned. Content comes from the feed."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..components import COLORS, Pill, button, card, label
from ..pages import header, page
from .common import HOSTING, WORLDS

STATUS = {
    "supported": ("Ready to host", "success"),
    "in-development": ("In development", "warning"),
    "planned": ("Planned", "neutral"),
}
ROADMAP = "/#roadmap"
HOSTABLE = ("ark-se", "ark")  # games Connect can host today


def status_pill(status):
    return STATUS.get(status, STATUS["planned"])


class GameTile(QWidget):
    """A stylised tile: the game's initial on a brand gradient. No logos or game art."""

    def __init__(self, name, size=72):
        super().__init__()
        self.initial = next((ch for ch in name if ch.isalnum()), "?").upper()
        self.setFixedSize(size, size)
        self.setAccessibleName(f"{name} tile")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0, QColor(COLORS["accentHighlight"]))
        gradient.setColorAt(0.55, QColor(COLORS["accentAction"]))
        gradient.setColorAt(1, QColor("#3A1016"))
        painter.setPen(QColor(255, 255, 255, 36))
        painter.setBrush(gradient)
        radius = rect.width() * 0.22
        painter.drawRoundedRect(rect, radius, radius)
        font = QFont(self.font())
        font.setPixelSize(int(rect.height() * 0.46))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.initial)


class GamesView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        header(layout, "Games", "What you can host with Sharever. More are on the way.")
        self.featured = QVBoxLayout()
        self.featured.setSpacing(14)
        layout.addLayout(self.featured)
        self.planned_title = label("Planned", "group")
        layout.addWidget(self.planned_title)
        self.grid = QGridLayout()
        self.grid.setSpacing(12)
        for column in range(3):
            self.grid.setColumnStretch(column, 1)
        layout.addLayout(self.grid)
        self.roadmap = button("Vote and follow the roadmap", lambda: ctx.open_web(ROADMAP), "link", "External")
        self.roadmap.setToolTip("sharever.app/#roadmap")
        layout.addWidget(self.roadmap, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        self.hosts = []
        self.pills = {}
        self.shown = None
        if ctx.feed is not None:
            ctx.feed.changed.connect(self.refresh)
        if ctx.preparation is not None:
            ctx.preparation.changed.connect(self.refresh)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        if self.ctx.feed is not None:
            self.ctx.feed.refresh(opened=True)

    @staticmethod
    def clear(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def refresh(self, *_):
        games = self.ctx.feed.feed.games if self.ctx.feed is not None else ()
        if games != self.shown:
            self.shown = games
            self.clear(self.featured)
            self.clear(self.grid)
            self.hosts, self.pills = [], {}
            planned = [game for game in games if game.status == "planned"]
            for game in games:
                if game.status != "planned":
                    self.featured.addWidget(self.feature_card(game))
            for index, game in enumerate(planned):
                self.grid.addWidget(self.small_card(game), index // 3, index % 3)
            self.planned_title.setVisible(bool(planned))
        self.update_hosts()

    def update_hosts(self):
        prep = self.ctx.preparation
        ready = prep is None or prep.ready
        for control in self.hosts:
            control.setToolTip("Pick a world and start it on this PC" if ready else
                               "Download the ARK server files first. Connect walks you through it.")

    def host(self):
        prep = self.ctx.preparation
        self.ctx.open_view(WORLDS if prep is None or prep.ready else HOSTING)

    def feature_card(self, game):
        frame, layout = card(kind="hero", spacing=0, margins=(24, 22, 24, 22))
        row = QHBoxLayout()
        row.setSpacing(22)
        row.addWidget(GameTile(game.name, 96), 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(label(game.name, "hero", wrap=True), 1)
        pill = Pill(*status_pill(game.status))
        self.pills[game.id] = pill
        top.addWidget(pill, 0, Qt.AlignmentFlag.AlignTop)
        words.addLayout(top)
        if game.blurb:
            words.addWidget(label(game.blurb, "muted", wrap=True))
        if game.features:
            chips = QHBoxLayout()
            chips.setSpacing(6)
            for feature in game.features:
                chip = label(feature, "chip")
                chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                chips.addWidget(chip)
            chips.addStretch()
            words.addLayout(chips)
        if game.id in HOSTABLE:
            action = button("Host a world", self.host, "primary", "Play")
            action.setAccessibleName(f"Host a {game.name} world")
            self.hosts.append(action)
            words.addSpacing(4)
            words.addWidget(action, 0, Qt.AlignmentFlag.AlignLeft)
        row.addLayout(words, 1)
        layout.addLayout(row)
        return frame

    def small_card(self, game):
        frame, layout = card(spacing=8, margins=(18, 16, 18, 16))
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(GameTile(game.name, 44))
        top.addStretch()
        pill = Pill(*status_pill(game.status))
        self.pills[game.id] = pill
        top.addWidget(pill, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        layout.addWidget(label(game.name, "row-title", wrap=True))
        if game.blurb:
            layout.addWidget(label(game.blurb, "small", wrap=True))
        layout.addStretch()
        return frame
