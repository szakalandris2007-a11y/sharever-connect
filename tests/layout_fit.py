"""Nothing cut, nothing outside its box (build13, András: "nothing may overflow or be cut in half").

``problems(root)`` walks every visible widget under ``root`` and reports:

- cut: a one-line label whose text is wider than the label (Qt clips it without an ellipsis);
- wrap-cut: a wrapping label that needs more height than it has (its last line is cut);
- spill: a widget that reaches past the right or bottom edge of its parent (scroll areas excepted).

Used by tests/test_layout_fit.py at the window sizes and scales CI runs (scripts/layout_check.py), and by hand.
"""

from PySide6.QtWidgets import QAbstractScrollArea, QLabel, QWidget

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
                else:
                    widest = max(metrics.horizontalAdvance(line) for line in text.split("\n"))
                    if widest > inner.width() + SLACK:
                        found.append(("cut", text[:60], widest, inner.width()))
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
    return found
