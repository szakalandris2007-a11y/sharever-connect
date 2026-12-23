"""Nothing cut, nothing outside its box (build13, the owner: "nothing may overflow or be cut in half").

``problems(root)`` walks every visible widget under ``root`` and reports:

- cut: a one-line label whose text is wider than the label (Qt clips it without an ellipsis);
- wrap-cut: a wrapping label that needs more height than it has (its last line is cut);
- spill: a widget that reaches past the right or bottom edge of its parent (scroll areas excepted);
- button-cut: a button with words narrower than its words, icon and padding need (its sizeHint);
- too-wide: a page wider than a scroll area that never scrolls across (the window holds every page so): its
  right edge is cut off (23 Dec: a mod list's screen, 816 px in a 735 px window).

A one-line label marked as allowed to end in "…" (property ``elides``: a name, a summary, the whole on hover)
may be narrower than its words; no other one may (23 Dec: "First report coming soon" in 147 of its 186 px, and
Crews' "Paste the invite code a crew's owner…").

Used by tests/test_layout_fit.py at the window sizes and scales CI runs (scripts/layout_check.py), and by hand.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QAbstractScrollArea, QLabel, QScrollArea, QWidget

SLACK = 1   # px: rounding at fractional scales


def _text(widget):
    try:
        return widget.text() if callable(getattr(widget, "text", None)) else ""
    except RuntimeError:
        return ""


def _inside_scroll(widget):
    parent = widget.parentWidget()
    return parent is not None and (parent.objectName() == "qt_scrollarea_viewport"
                                   or isinstance(parent, QAbstractScrollArea))


def problems(root):
    found = []
    for widget in root.findChildren(QWidget):
        if not widget.isVisibleTo(root) or widget.width() <= 2 or widget.height() <= 2:
            continue
        if isinstance(widget, QLabel):
            text = widget.text()
            if text and not text.lstrip().startswith("<") and widget.pixmap().isNull():
                metrics = widget.fontMetrics()
                inner = widget.contentsRect()
                if widget.wordWrap():
                    need = widget.heightForWidth(widget.width())
                    if need > widget.height() + SLACK:
                        found.append(("wrap-cut", text[:60], need, widget.height()))
                elif not widget.property("elides"):
                    widest = max(metrics.horizontalAdvance(line) for line in text.split("\n"))
                    if widest > inner.width() + SLACK:
                        found.append(("cut", text[:60], widest, inner.width()))
                    elif widget.sizeHint().width() > widget.width() + SLACK:
                        found.append(("cut", text[:60], widget.sizeHint().width(), widget.width()))
        elif isinstance(widget, QAbstractButton) and _text(widget) and not _paints_itself(widget):
            hint = widget.sizeHint()
            if hint.width() > widget.width() + SLACK or hint.height() > widget.height() + SLACK:
                found.append(("button-cut", _text(widget)[:60], hint.width(), widget.width()))
        parent = widget.parentWidget()
        if parent is None or not parent.isVisibleTo(root) or _inside_scroll(widget):
            continue
        if parent.inherits("QStackedWidget") or widget.inherits("QScrollBar"):
            continue
        if parent.maximumHeight() < 16_777_215 and parent.maximumHeight() < widget.geometry().bottom():
            continue   # a group folding shut clips its rows on purpose
        geometry = widget.geometry()
        over_x = geometry.right() + 1 - parent.width()
        over_y = geometry.bottom() + 1 - parent.height()
        if over_x > SLACK or over_y > SLACK:
            name = type(widget).__name__ + (":" + _text(widget)[:40] if _text(widget) else
                                            ("#" + widget.objectName() if widget.objectName() else ""))
            found.append(("spill", name, max(over_x, 0), max(over_y, 0)))
    found.extend(too_wide(root))
    return found


def _paints_itself(control):
    """A button Connect's own class draws (the sidebar's rows): its own words, not the style's."""
    for kind in type(control).__mro__:
        if kind.__module__.startswith(("PySide6", "shiboken6")) or kind is object:
            return False
        if "paintEvent" in vars(kind):
            return True
    return False


def too_wide(root):
    """Pages wider than a scroll area, inside ``root`` or holding it, that never scrolls across."""
    areas = [area for area in root.findChildren(QScrollArea) if area.isVisibleTo(root)]
    holder = root.parentWidget()
    while holder is not None:
        if isinstance(holder, QScrollArea):
            areas.append(holder)
        holder = holder.parentWidget()
    found = []
    for area in areas:
        page = area.widget()
        if page is None or not page.isVisibleTo(area) or area.viewport().width() <= 2:
            continue
        if area.horizontalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAlwaysOff:
            continue
        if page.width() > area.viewport().width() + SLACK:
            found.append(("too-wide", type(page).__name__, page.width(), area.viewport().width()))
    return found
