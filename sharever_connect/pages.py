"""Page scaffolding shared by every view."""

from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from .components import card, divider, label

__all__ = ("page", "header", "surface", "divider")


def page():
    widget = QWidget()
    widget.setObjectName("page")
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(32, 26, 32, 28)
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
    summary.setVisible(bool(subtitle))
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
