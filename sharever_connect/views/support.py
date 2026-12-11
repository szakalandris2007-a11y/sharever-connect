"""Support: how to help keep Sharever free, and a nod to the tools it was built with.

Support is optional and happens on external pages; nothing here takes payment details.
"""

import math

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QTimer, QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..components import COLORS, button, card, icon, label, mark_pixmap, reduces_motion, repolish
from ..pages import page

# One place for the external pages. A card is skipped when its URL is empty.
SUPPORT_LINKS = {
    "patreon": "https://www.patreon.com/cw/sharever",
    "coffee": "https://buymeacoffee.com/sharever",
    "github": "https://github.com/sponsors/szakalandris2007-a11y",
}
SOURCE_URL = "https://github.com/szakalandris2007-a11y/sharever-connect"

OPTIONS = (
    ("patreon", "Patreon", "Chip in every month", "Open Patreon"),
    ("coffee", "Buy Me a Coffee", "Buy me a coffee, once or now and then", "Open Buy Me a Coffee"),
    ("github", "GitHub Sponsors", "Sponsor on GitHub, monthly or once", "Open GitHub Sponsors"),
)

REASSURANCE = (
    ("Users", "Everyone gets the same app, every feature, whether you chip in or not."),
    ("Key", "Payments happen on those pages. No payment details ever pass through Sharever."),
    ("Cpu", "Your PCs do the hosting, so there’s no server bill to cover."),
)


def heart_path(center, size):
    """A heart outline centred on ``center`` that fits in a ``size`` square."""
    x, y, s = center.x(), center.y(), size / 24
    path = QPainterPath(QPointF(x, y + 8 * s))
    path.cubicTo(x - 10 * s, y + 2 * s, x - 8 * s, y - 9 * s, x, y - 4.5 * s)
    path.cubicTo(x + 8 * s, y - 9 * s, x + 10 * s, y + 2 * s, x, y + 8 * s)
    return path


class Motion(QWidget):
    """A widget with a clock that runs only while it is on screen and motion is allowed."""

    def __init__(self):
        super().__init__()
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.update)
        self.static = True

    def showEvent(self, event):
        super().showEvent(event)
        self.static = reduces_motion()
        if not self.static:
            self.clock.start()
            self.timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def seconds(self):
        return 0.0 if self.static or not self.clock.isValid() else self.clock.elapsed() / 1000


class Heart(Motion):
    """Crimson heart in a soft ring with a slow pulse."""

    def __init__(self, size=96):
        super().__init__()
        self.setFixedSize(size, size)
        self.setAccessibleName("Heart")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(self.width() / 2, self.height() / 2)
        beat = 0.5 + 0.5 * math.sin(self.seconds() * 2 * math.pi / 2.4)
        radius = self.width() / 2 - 4
        glow = QRadialGradient(center, radius)
        glow.setColorAt(0, QColor(232, 54, 70, int(60 + 40 * beat)))
        glow.setColorAt(1, QColor(232, 54, 70, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(center, radius, radius)
        ring = QColor(COLORS["accent"])
        ring.setAlphaF(0.55)
        painter.setPen(QPen(ring, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, radius * 0.72, radius * 0.72)
        scale = 1 + 0.06 * beat
        painter.setPen(QPen(QColor(COLORS["accentHighlight"]), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        fill = QColor(COLORS["accent"])
        fill.setAlphaF(0.22)
        painter.setBrush(fill)
        painter.drawPath(heart_path(center, self.width() * 0.42 * scale))


def paint_name(painter, name, center):
    """A tool's name in a small crimson-outlined pill: plain text, no third-party marks."""
    font = painter.font()
    font.setPixelSize(12)
    font.setWeight(font.Weight.DemiBold)
    painter.setFont(font)
    width = painter.fontMetrics().horizontalAdvance(name) + 20
    box = QRectF(center.x() - width / 2, center.y() - 13, width, 26)
    stroke = QColor(COLORS["accent"])
    stroke.setAlphaF(0.55)
    painter.setPen(QPen(stroke, 1.2))
    painter.setBrush(QColor("#24161A"))
    painter.drawRoundedRect(box, 13, 13)
    painter.setPen(QColor(COLORS["accentHighlight"]))
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, name)


class Orbit(Motion):
    """The three tools' names circling the Sharever mark, slowly."""

    KINDS = ("Claude", "ChatGPT", "Lovable")
    PERIOD = 36.0  # seconds per turn

    def __init__(self):
        super().__init__()
        self.setFixedSize(230, 190)
        self.setAccessibleName("Claude, ChatGPT and Lovable around the Sharever mark")
        self.mark = mark_pixmap(40)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(self.width() / 2, self.height() / 2)
        track = QColor(COLORS["border"])
        painter.setPen(QPen(track, 1, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        rx, ry = 86, 66
        painter.drawEllipse(center, rx, ry)
        painter.drawPixmap(QPointF(center.x() - 20, center.y() - 20), self.mark)
        turn = self.seconds() / self.PERIOD * 2 * math.pi
        for index, kind in enumerate(self.KINDS):
            angle = turn + index * 2 * math.pi / 3 - math.pi / 2
            spot = QPointF(center.x() + rx * math.cos(angle), center.y() + ry * math.sin(angle))
            paint_name(painter, kind, spot)


class OptionCard(QFrame):
    """One external support option. Lifts a little on hover."""

    def __init__(self, title, detail, action_text, url, open_url):
        super().__init__()
        self.setObjectName("option")
        self.setProperty("hover", False)
        layout = QVBoxLayout(self)
        self.base = (22, 20, 22, 20)
        layout.setContentsMargins(*self.base)
        layout.setSpacing(6)
        layout.addWidget(label(title, "section"))
        layout.addWidget(label(detail, "muted", wrap=True))
        layout.addSpacing(8)
        self.button = button(action_text, lambda: open_url(url), "secondary", "External")
        self.button.setToolTip(url)
        self.button.setAccessibleName(f"{action_text} in your browser")
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        self.url = url

    def enterEvent(self, event):
        super().enterEvent(event)
        self._lift(True)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._lift(False)

    def _lift(self, up):
        self.setProperty("hover", up)
        left, top, right, bottom = self.base
        shift = 2 if up and not reduces_motion() else 0
        self.layout().setContentsMargins(left, top - shift, right, bottom + shift)
        repolish(self)


class SupportView(QWidget):
    def __init__(self, ctx, open_url=None):
        super().__init__()
        self.ctx = ctx
        self.open_url = open_url or self.open_external
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)

        # Hero -----------------------------------------------------------------------------------
        hero, hero_layout = card(kind="hero", spacing=0, margins=(28, 26, 28, 26))
        body = QHBoxLayout()
        body.setSpacing(24)
        words = QVBoxLayout()
        words.setSpacing(8)
        words.addWidget(label("SUPPORT", "eyebrow"))
        words.addWidget(label("Free stays free.", "hero"))
        words.addWidget(label("Sharever is free for everyone, forever. Chip in only if you’re having fun. "
                              "It never unlocks anything.",
                              "muted", wrap=True))
        body.addLayout(words, 1)
        self.heart = Heart()
        body.addWidget(self.heart, 0, Qt.AlignmentFlag.AlignVCenter)
        hero_layout.addLayout(body)
        layout.addWidget(hero)

        # Options --------------------------------------------------------------------------------
        options = QGridLayout()
        options.setSpacing(12)
        self.options = {}
        for key, title, detail, action in OPTIONS:
            url = SUPPORT_LINKS.get(key, "")
            if not url:
                continue
            option = OptionCard(title, detail, action, url, self.open_url)
            self.options[key] = option
            options.addWidget(option, 0, len(self.options) - 1)
            options.setColumnStretch(len(self.options) - 1, 1)
        if self.options:
            layout.addLayout(options)

        # Reassurance ----------------------------------------------------------------------------
        for name, text in REASSURANCE:
            line = QFrame()
            line.setObjectName("reassure")
            row = QHBoxLayout(line)
            row.setContentsMargins(16, 12, 16, 12)
            row.setSpacing(12)
            glyph = QLabel()
            glyph.setPixmap(icon(name, "accentHighlight", 18).pixmap(18, 18))
            row.addWidget(glyph)
            row.addWidget(label(text, "body", wrap=True), 1)
            layout.addWidget(line)

        # Open source ----------------------------------------------------------------------------
        source = QFrame()
        source.setObjectName("reassure")
        row = QHBoxLayout(source)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(12)
        glyph = QLabel()
        glyph.setPixmap(icon("Link", "accentHighlight", 18).pixmap(18, 18))
        row.addWidget(glyph)
        row.addWidget(label("Sharever Connect is open source (GPL-3.0). Read the code, report a bug or help build it.",
                            "body", wrap=True), 1)
        self.source_button = button("View on GitHub", lambda: self.open_url(SOURCE_URL), "secondary", "External")
        self.source_button.setToolTip(SOURCE_URL)
        self.source_button.setAccessibleName("View Sharever Connect’s code on GitHub in your browser")
        row.addWidget(self.source_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(source)

        # Behind the machine ---------------------------------------------------------------------
        machine, machine_layout = card(spacing=0, margins=(28, 24, 28, 24))
        inner = QHBoxLayout()
        inner.setSpacing(24)
        text = QVBoxLayout()
        text.setSpacing(8)
        text.addWidget(label("BEHIND THE MACHINE", "eyebrow"))
        text.addWidget(label("A tip of the hat to the AI co-pilots.", "section"))
        text.addWidget(label("Built with Claude, ChatGPT and Lovable. Endless architectural debates, zero cloud "
                             "markups, and one shared mission: play together, host together.", "muted", wrap=True))
        chips = QHBoxLayout()
        chips.setSpacing(8)
        for kind in Orbit.KINDS:
            chips.addWidget(label(kind, "chip"))
            chips.addSpacing(6)
        chips.addStretch()
        text.addSpacing(6)
        text.addLayout(chips)
        text.addSpacing(10)
        self.community = label("Powered by players.", "row-title")
        text.addWidget(self.community)
        text.addStretch()
        inner.addLayout(text, 1)
        self.orbit = Orbit()
        inner.addWidget(self.orbit, 0, Qt.AlignmentFlag.AlignVCenter)
        machine_layout.addLayout(inner)
        layout.addWidget(machine)
        layout.addStretch()

    def open_external(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            from ..components import dialog
            dialog(self.window(), "Couldn’t open your browser", f"Open {url} in your browser.", warning=True)
