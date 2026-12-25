"""The parts of Connect's own Settings page (0.5.6): a row with its "?" beside its name, a card that is always open
and a card that leads to a page of its own."""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ..components import FoldCard, IconTile, OneLine, SettingRow, chevron_icon, hint, label, repolish, show_if
from ..layouts import layout_at, widget_at


class Row(SettingRow):
    """A setting: its name, a "?" right beside it when the name doesn't say it all, and its control. ``why`` is what
    the "?" says; the search still finds the row by those words and shows them as its line."""

    def __init__(self, title, control=None, why="", line=""):
        super().__init__(title, line, control)
        self.why_text = why
        words = layout_at(self.layout(), 0)
        self.layout().setAlignment(words, Qt.AlignmentFlag.AlignVCenter)   # a name alone stands level with its control
        if why:
            words.removeWidget(self.title)
            self.title.setWordWrap(False)   # short names; the "?" stays beside the last word
            top = QHBoxLayout()
            top.setSpacing(8)
            top.addWidget(self.title)
            self.mark = hint(why)
            top.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)
            top.addStretch(1)
            words.insertLayout(0, top)
            if not line:
                self.detail.setText(why)   # for the search only: on the page the "?" says it
                self.detail.hide()

    def set_detail(self, text):
        super().set_detail(text)
        if not text and self.why_text:
            self.detail.setText(self.why_text)


class OpenCard(FoldCard):
    """A card on Settings' first page: always open, no header of its own (settings_tiles.TileCard puts its name inside). It is a
    FoldCard so that the search and Take me there treat it like every other group: "open it" brings its page."""

    BODY = (4, 4, 4, 4)

    def __init__(self, glyph, title, rows):
        self.on_screen = lambda: True   # Settings says whether the card's page is the one shown
        super().__init__(glyph, title, rows=rows, expanded=True, body_margins=self.BODY)
        self.header.hide()
        first = widget_at(self.rows_layout, 0)   # the line under a header that isn't there
        if first is not None:
            first.hide()

    @property
    def expanded(self):
        return self.on_screen()

    def set_expanded(self, expanded, animate=True):
        if expanded and not self.on_screen():
            self.toggled.emit(True)


class PageCard(QFrame):
    """A card that opens a page: a picture, a name, one line and an arrow. The whole card is the button."""

    clicked = Signal()

    def __init__(self, glyph, title, line="", picture=None):
        super().__init__()
        self.setObjectName("card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAccessibleName(title)
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 14, 18, 14)
        row.setSpacing(14)
        self.tile = picture if picture is not None else IconTile(glyph)
        row.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = OneLine(title, "row-heading")
        self.line = OneLine(line, "small")
        words.addWidget(self.title)
        words.addWidget(self.line)
        show_if(self.line, bool(line))
        row.addLayout(words, 1)
        arrow = label("")
        arrow.setPixmap(chevron_icon(0, "secondary", 16).pixmap(QSize(16, 16)))
        row.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        self._pressed = False

    def set_words(self, title, line=""):
        if title != self.title.text():
            self.title.setText(title)
            self.setAccessibleName(title)
        if line != self.line.text():
            self.line.setText(line)
        self.line.setVisible(bool(line))

    def _light(self, on):
        self.setProperty("hover", on)
        repolish(self)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._light(True)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._light(False)

    def mousePressEvent(self, event):
        self._pressed = event.button() == Qt.MouseButton.LeftButton
        event.accept()

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, False
        event.accept()
        if pressed and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
