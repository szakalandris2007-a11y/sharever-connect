"""Component playground: every shared building block on one page, in each of its states.

For working on the look without a linked PC, a world or the network: nothing here talks to sharever.app,
ARK or the disk. Run it with ``python -m sharever_connect.playground``; the redesign's screenshots and
tests build the same page offscreen (tests/test_playground.py). Not reachable from the app itself.
"""

import sys

from PySide6.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from .components import (
    COLORS, MOTION, TONES, Activity, CheckCircle, Collapsible, Dot, Meter, Pill, SettingRow, Skeleton, Stepper,
    Toast, Toggle, apply_theme, button, card, hinted, icon, label, line_edit, link_line, load_fonts,
)

LABEL_ROLES = ("hero", "section", "row-title", "body", "muted", "small", "caption", "eyebrow", "mono", "error")
BUTTON_KINDS = ("primary", "secondary", "ghost", "link")
PILL_TONES = ("neutral", "success", "warning", "error", "accent")
TOAST_TONES = ("info", "success", "warning", "error")


def section(title, *rows):
    box, layout = card(spacing=12, margins=(20, 18, 20, 18))
    layout.addWidget(label(title.upper(), "eyebrow"))
    for item in rows:
        if isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    layout.addStretch()   # rows sit at the top when the card next to it is taller
    return box


def line(*widgets, spacing=10):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch()
    return layout


class Playground(QWidget):
    """The page. ``sections`` maps each section's title to its card, for tests and screenshots."""

    def __init__(self):
        super().__init__()
        self.setObjectName("playground")
        self.setWindowTitle("Sharever Connect · Component playground")
        self.sections = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("playgroundBody")
        body.setStyleSheet(f"#playgroundBody {{ background: {COLORS['canvas']}; }}")
        grid = QGridLayout(body)
        grid.setContentsMargins(32, 28, 32, 28)
        grid.setSpacing(16)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        cards = [
            ("Colours", self.colours()),
            ("Type", *(label(f"{role} · Play together, host together.", role) for role in LABEL_ROLES)),
            ("Buttons", line(*(button(kind.title(), lambda: None, kind) for kind in BUTTON_KINDS)),
             line(button("Start", lambda: None, "primary", "Play"), button("Refresh", lambda: None, "secondary", "Refresh"),
                  self.disabled(button("Start", lambda: None, "primary", "Play")),
                  self.disabled(button("Disabled", lambda: None, "secondary")))),
            ("Status", line(*(Pill(tone.title(), tone) for tone in PILL_TONES)),
             line(*(Dot(tone, 10) for tone in TONES), spacing=14)),
            ("Progress", self.meter(0.42), self.meter(0.93), Activity(), Skeleton(rows=2)),
            ("Steps", self.stepper(), self.checks()),
            ("Controls", SettingRow("Keep Connect in the notification area", "So friends can join while the window is closed.",
                                    Toggle("Keep Connect in the notification area")),
             line_edit("Search help"), hinted("A line with a hint", "The hint opens on hover or focus.")),
            ("Text links", link_line("Newer save on Laptop · getting it… 45%", lambda: None),
             Collapsible("A section that opens", label("What's inside it.", "body", wrap=True))),
            ("Notices", *(Toast(f"{tone.title()} notice", "A short line that says what happened.", tone)
                          for tone in TOAST_TONES)),
            ("Motion", *(label(f"{name}: {ms} ms", "mono") for name, ms in MOTION.items())),
            ("Games", self.games()),
            ("Map picker", self.map_picker()),
        ]
        for index, (title, *rows) in enumerate(cards):
            box = section(title, *rows)
            self.sections[title] = box
            grid.addWidget(box, index // 2, index % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(len(cards) // 2 + 1, 1)

    @staticmethod
    def games():
        from .map_tiles import GameTile
        return line(GameTile())

    def map_picker(self):
        from .map_tiles import MapTile, map_names
        grid = QGridLayout()
        grid.setSpacing(10)
        self.map_tiles = []
        for index, name in enumerate(map_names()):
            tile = MapTile(name)
            tile.setChecked(index == 0)
            self.map_tiles.append(tile)
            grid.addWidget(tile, index // 4, index % 4)   # four per row (board W2-1)
        return grid

    @staticmethod
    def disabled(widget):
        widget.setEnabled(False)
        return widget

    @staticmethod
    def meter(value):
        meter = Meter()
        meter.set_value(value)
        return meter

    @staticmethod
    def stepper():
        steps = Stepper(["Preparing", "Starting", "Ready", "Playing"])
        steps.set_current(2)
        return steps

    @staticmethod
    def checks():
        circles = []
        for done, current in ((True, False), (False, True), (False, False)):
            circle = CheckCircle(20)
            circle.set_state(done, current)
            circles.append(circle)
        return line(*circles)

    @staticmethod
    def colours():
        grid = QGridLayout()
        grid.setSpacing(8)
        for index, (name, value) in enumerate(COLORS.items()):
            swatch = QWidget()
            swatch.setFixedSize(28, 28)
            swatch.setStyleSheet(f"background: {value}; border: 1px solid {COLORS['border']}; border-radius: 6px;")
            cell = QHBoxLayout()
            cell.setSpacing(8)
            cell.addWidget(swatch)
            cell.addWidget(label(f"{name} {value}", "small"))
            cell.addStretch()
            grid.addLayout(cell, index // 3, index % 3)
        return grid


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    load_fonts()
    apply_theme(app)
    page = Playground()
    page.setWindowIcon(icon("Sparkle", "accent", 32))
    page.resize(1280, 820)
    page.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
