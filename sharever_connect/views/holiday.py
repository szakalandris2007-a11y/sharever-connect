"""A small holiday message at the top of Home, the same as sharever.app shows, on the same days.

Local calendar days, inclusive. The 2026 Holiday Drop teaser (Dec 8–23 and Dec 27–31) shows in 2026 only;
Christmas (Dec 24–26) and New Year (Jan 1–3) come back every year. Closing it hides that season of that
year; Settings → General turns the messages off. No snow and no animation: Connect runs while you host.
"""

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import button, card, label, show_if

DROP_PATH = "/#holiday-drop"     # the Holiday Drop section on sharever.app
TEASER = ("🎄 Happy holidays, adventurers. I’m preparing a little something for you. ✨", "See what’s coming")
CHRISTMAS = ("🎄 Happy holidays, adventurers. More time together. More adventures. More memories. Wishing you and "
             "your crew a wonderful holiday season. — Sharever", None)
NEW_YEAR = ("🎆 Happy New Year, adventurers. More time together. More adventures. More memories. — Sharever", None)
# (season, years it shows or None for every year, first (month, day), last (month, day), (text, link text))
SEASONS = (
    ("teaser", (2026,), (12, 8), (12, 23), TEASER),
    ("christmas", None, (12, 24), (12, 26), CHRISTMAS),
    ("winter", (2026,), (12, 27), (12, 31), TEASER),
    ("newyear", None, (1, 1), (1, 3), NEW_YEAR),
)


def season(today=None):
    """(key such as "christmas-2026", text, link text or None) for ``today``, or None outside every season."""
    today = today or date.today()
    for name, years, first, last, (text, link) in SEASONS:
        if (years is None or today.year in years) and first <= (today.month, today.day) <= last:
            return f"{name}-{today.year}", text, link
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
        self.link = button("", lambda checked=False: ctx.open_web(DROP_PATH), "link", "External")
        self.link.setToolTip("Opens the Holiday Drop on sharever.app")
        line.addWidget(self.link, 0, Qt.AlignmentFlag.AlignVCenter)
        self.close = button("Close", self.dismiss, "ghost")
        self.close.setAccessibleName("Close the holiday message")
        line.addWidget(self.close, 0, Qt.AlignmentFlag.AlignVCenter)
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
        self.key, text, link = now
        self.text.setText(text)
        self.text.setAccessibleName(text)
        self.link.setVisible(link is not None)
        if link:
            self.link.setText(link)

    def dismiss(self):
        ui = getattr(self.ctx, "ui", None)
        if ui is not None and self.key:
            kept = [item for item in tuple(ui.holiday_dismissed) if item != self.key][-39:]
            ui.set(holiday_dismissed=(*kept, self.key))
        self.setVisible(False)
