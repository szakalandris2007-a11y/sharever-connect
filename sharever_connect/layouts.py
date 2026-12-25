"""Reading what a Qt layout holds.

``layout.itemAt(i)`` leaves Python an item that Qt deletes when its widget goes to another layout. PySide isn't told,
and the next object at that address can end the process (an access violation, 23 Dec). Here Python lets go of the item
at once. Only for Qt's own layouts: one written in Python keeps its items itself."""

import shiboken6
from PySide6.QtWidgets import QBoxLayout, QFormLayout, QGridLayout, QStackedLayout

_QTS = (QBoxLayout, QGridLayout, QFormLayout, QStackedLayout)


def _read(layout, index, ask=None):
    """(widget, inner layout) at ``index``; with ``ask``, what that says about the item instead."""
    item = layout.itemAt(index)
    if item is None:
        return None, None
    said = ask(item) if ask is not None else None
    widget = item.widget()
    inner = item.layout() if widget is None else None
    # An inner layout is its own item, and a spacer may be kept by whoever made it: both live on.
    if widget is not None and isinstance(layout, _QTS):
        shiboken6.invalidate(item)
    return (widget, inner) if ask is None else said


def shows_at(layout, index):
    """Whether what is at ``index`` takes room now: a hidden widget and an empty layout don't."""
    return _read(layout, index, lambda item: not item.isEmpty()) is True


def space_at(layout, index):
    """Whether a plain space is at ``index``."""
    return _read(layout, index, lambda item: item.spacerItem() is not None) is True


def widget_at(layout, index):
    """The widget at ``index``, or None."""
    return _read(layout, index)[0]


def layout_at(layout, index):
    """The layout at ``index``, or None."""
    return _read(layout, index)[1]
