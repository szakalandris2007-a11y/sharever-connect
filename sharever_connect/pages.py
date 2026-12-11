"""Page scaffolding shared by every view."""

from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from .components import card, divider, label, show_if

__all__ = ("page", "header", "surface", "divider")


PAGE_SIDE = 32          # a page's side margin in a normal window
MAX_CONTENT = 1440      # in a very wide window the cards stop growing and sit centred: lines stay readable


class Page(QWidget):
    """A view's page: at most MAX_CONTENT wide, centred, with PAGE_SIDE margins below that."""

    def resizeEvent(self, event):
        super().resizeEvent(event)
        layout = self.layout()
        if layout is not None:
            side = max(PAGE_SIDE, (self.width() - MAX_CONTENT) // 2)
            margins = layout.contentsMargins()
            if margins.left() != side:
                layout.setContentsMargins(side, margins.top(), side, margins.bottom())


def page():
    widget = Page()
    widget.setObjectName("page")
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(PAGE_SIDE, 26, PAGE_SIDE, 28)
    layout.setSpacing(16)
    return widget, layout


def header(layout, title, subtitle=""):
    """Title and one-line summary on the left, returns the right-hand action row."""
    bar = QHBoxLayout()
    bar.setSpacing(8)
    words = QVBoxLayout()
    words.setSpacing(4)
    heading = label(title, "title")
    words.addWidget(heading)
    summary = label(subtitle, "muted", wrap=True)
    show_if(summary, bool(subtitle))
    words.addWidget(summary)
    bar.addLayout(words, 1)
    actions = QHBoxLayout()
    actions.setSpacing(8)
    bar.addLayout(actions)
    layout.addLayout(bar)
    return heading, summary, actions


def surface():
    """Compatibility helper for panels that build their own card."""
    widget, layout = card(spacing=9, margins=(22, 18, 22, 18))
    return widget, layout


def framed(widget):
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(widget)
    return frame
