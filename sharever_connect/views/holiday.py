"""A short holiday greeting at the top of Home, on quiet days, and nothing more: no gift, no drop, no link
(the owner, 19 Dec: "elég kellemes ünnepeket kívánni").

Local calendar days, inclusive, every year: happy holidays from Dec 20 to Dec 31, happy new year from Jan 1 to
Jan 3. Closing it hides that season of that year; Settings → General turns the messages off. No snow and no
animation: Connect runs while you host.
"""

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import IconButton, card, label, show_if

HOLIDAYS = "🎄 Happy holidays! Wishing you and your crew a wonderful time together."
NEW_YEAR = "🎆 Happy New Year! More time together, more adventures."
# (season, first (month, day), last (month, day), text)
SEASONS = (
    ("holidays", (12, 20), (12, 31), HOLIDAYS),
    ("newyear", (1, 1), (1, 3), NEW_YEAR),
)


def season(today=None):
    """(key such as "holidays-2026", text) for ``today``, or None outside every season."""
    today = today or date.today()
    for name, first, last, text in SEASONS:
        if first <= (today.month, today.day) <= last:
            return f"{name}-{today.year}", text
    return None


class HolidayCard(QWidget):
    """Dark card, rounded, subtle border (the app's card style), with Close."""

    def __init__(self, ctx, today=date.today):
        super().__init__()
        self.ctx, self.today = ctx, today
        frame, layout = card(spacing=6, margins=(18, 12, 12, 12))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        line = QHBoxLayout()
        line.setSpacing(10)
        self.text = label("", "body", wrap=True)
        font = self.text.font()
        # Windows draws the emoji from Segoe UI Emoji; without it they'd show as boxes.
        font.setFamilies([*font.families(), "Segoe UI Emoji"])
        self.text.setFont(font)
        line.addWidget(self.text, 1)
        self.close_button = IconButton("Close", "Close the holiday message", self.dismiss)
        line.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(line)
        self.key = None
        self.refresh()

    def refresh(self):
        ui = getattr(self.ctx, "ui", None)
        now = season(self.today())
        shown = (now is not None and ui is not None and ui.holiday_messages
                 and now[0] not in tuple(ui.holiday_dismissed))
        show_if(self, bool(shown))
        if not shown:
            return
        self.key, text = now
        self.text.setText(text)
        self.text.setAccessibleName(text)

    def dismiss(self):
        ui = getattr(self.ctx, "ui", None)
        if ui is not None and self.key:
            kept = [item for item in tuple(ui.holiday_dismissed) if item != self.key][-39:]
            ui.set(holiday_dismissed=(*kept, self.key))
        self.setVisible(False)
