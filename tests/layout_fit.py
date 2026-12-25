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

import re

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
                elif len(getattr(widget, "words", ())) > 1 and callable(getattr(widget, "shown_text", None)):
                    if widget.shown_text() not in widget.words:   # parts.FitLine: a shorter way to say it may stand there
                        found.append(("cut", widget.words[-1][:60], metrics.horizontalAdvance(widget.words[-1]),
                                      inner.width()))
                elif not widget.property("elides"):
                    widest = max(metrics.horizontalAdvance(line) for line in text.split("\n"))
                    if widest > inner.width() + SLACK:
                        found.append(("cut", text[:60], widest, inner.width()))
                    elif widget.sizeHint().width() > widget.width() + SLACK:
                        found.append(("cut", text[:60], widget.sizeHint().width(), widget.width()))
        elif isinstance(widget, QAbstractButton) and _text(widget) and not _paints_itself(widget):
            hint = widget.sizeHint()
            if callable(getattr(widget, "wordWrap", None)) and widget.wordWrap():   # its words wrap: as tall as they need
                need = widget.heightForWidth(widget.width())
                if need > widget.height() + SLACK:
                    found.append(("wrap-cut", _text(widget)[:60], need, widget.height()))
            elif hint.width() > widget.width() + SLACK or hint.height() > widget.height() + SLACK:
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


# Small windows (23 Dec: a friend's small laptop) ----------------------------------------------------------------
# The inside of Connect's window as it opens there, in Qt's own pixels (window.opening_geometry with a 48 px task
# bar and Windows' own frame; the window can't be made smaller), and the room Windows leaves above the task bar:
# 1366x768 and 1920x1080 at 100, 125, 150 and 175 %. Logical sizes: no scale needed, so one process does them all.
SCREENS = tuple((width, height, scale) for width, height in ((1366, 768), (1920, 1080))
                for scale in (1, 1.25, 1.5, 1.75))
TASK_BAR = 48
FEW_LETTERS = 9   # a name cut to fewer than these says nothing any more ("Pri…")


def small_windows():
    """[(window size, work area size)] for SCREENS, narrowest window first."""
    from sharever_connect.components import TOKENS
    from sharever_connect.window import opening_geometry
    desktop = TOKENS["desktop"]
    found = {}
    for width, height, scale in SCREENS:
        area = (int(width / scale), int(height / scale) - TASK_BAR)
        size = opening_geometry(tuple(desktop["defaultWindow"]), tuple(desktop["minimumWindow"]), (0, 0, *area),
                                (8, 31, 8, 8))[2:]
        found[size] = area
    return sorted(found.items())


def _managed(layout):
    """Every widget ``layout`` places, nested layouts included."""
    from sharever_connect.layouts import layout_at, widget_at

    for index in range(layout.count()):
        widget, inner = widget_at(layout, index), layout_at(layout, index)
        if widget is not None:
            yield widget
        elif inner is not None:
            yield from _managed(inner)


def _say(widget):
    words = " ".join(_text(widget).split())[:50]
    return f"{type(widget).__name__} {words!r}" if words else f"{type(widget).__name__} #{widget.objectName()}"


def squeezed(root):
    """What a window too narrow for a page's columns does to them, besides cut words (``problems``):

    - squeezed: a wrapping label narrower than its longest word, or a column a few letters wide;
    - few letters: a name that may end in "…" with next to nothing of it left;
    - under minimum: a control or label narrower than the least it asks for;
    - overlap: two parts of one layout on top of each other;
    - sideways: anything but a box of settings lines or a log that scrolls across."""
    from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit
    found = []
    for widget in [root, *root.findChildren(QWidget)]:
        if not widget.isVisibleTo(root) or _folded(widget, root):
            continue
        if isinstance(widget, QLabel) and widget.pixmap().isNull() and widget.text() \
                and not widget.text().lstrip().startswith("<"):
            words, metrics = widget.text(), widget.fontMetrics()
            shows = re.sub(r"<[^>]+>", "", QLabel.text(widget)) if widget.textFormat() == Qt.TextFormat.RichText \
                else QLabel.text(widget)   # a link's words, not its address
            pieces = shows.replace("\u200b", " ").split() or [""]   # where a long word may break
            if widget.wordWrap():
                longest = max(pieces, key=metrics.horizontalAdvance)
                if metrics.horizontalAdvance(longest) > widget.contentsRect().width() + SLACK:
                    found.append(("squeezed", _say(widget), f"{longest[:30]!r} in {widget.width()} px"))
                elif widget.width() < 110 and widget.height() >= 4 * metrics.height():
                    found.append(("squeezed", _say(widget), f"a column of {widget.width()} px"))
            shown = getattr(widget, "shown_text", None)
            if callable(shown) and shown() != words and len(shown().rstrip("\u2026")) < FEW_LETTERS:
                found.append(("few letters", _say(widget), f"{shown()!r} in {widget.width()} px"))
        if isinstance(widget, (QLabel, QAbstractButton, QLineEdit, QComboBox, QAbstractSpinBox)) \
                and not isinstance(widget.parentWidget(), QLineEdit):   # its own small x
            least = max(widget.minimumWidth(), min(widget.minimumSizeHint().width(), widget.maximumWidth()))
            if widget.width() + SLACK < least and not (isinstance(widget, QLabel) and widget.wordWrap()):
                found.append(("under minimum", _say(widget), widget.width(), least))
        if isinstance(widget, QAbstractScrollArea) and not isinstance(widget, (QPlainTextEdit, QTextEdit)):
            across = widget.horizontalScrollBar()
            if across.maximum() > 0 and widget.horizontalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAlwaysOff:
                found.append(("sideways", _say(widget), across.maximum()))
        layout = widget.layout()
        if layout is None or layout.inherits("QStackedLayout"):
            continue
        placed = [part for part in _managed(layout) if part.parentWidget() is widget and part.isVisibleTo(root)
                  and part.width() > 2 and part.height() > 2]
        for index, first in enumerate(placed):
            for second in placed[index + 1:]:
                both = first.geometry().intersected(second.geometry())
                if both.width() > SLACK and both.height() > SLACK:
                    found.append(("overlap", _say(first), _say(second), f"{both.width()}x{both.height()} px"))
    return found


def _folded(widget, root):
    """In a closed or closing group, held lower than what it holds (its maximum height)."""
    while widget is not root and widget is not None:
        parent = widget.parentWidget()
        if parent is not None and (parent.height() <= 2 or parent.maximumHeight() < 16_777_215
                                   and widget.geometry().bottom() > parent.height()):
            return True
        widget = parent
    return False


def shortcut_marks(root):
    """Controls with words whose "&" Qt takes as a shortcut mark: it is left out, and Alt and a letter presses them.
    Every button in the app comes from plain_buttons, which shows it as written (test_plain_buttons)."""
    found = []
    for widget in [root, *root.findChildren(QWidget)]:
        if isinstance(widget, QAbstractButton) and not widget.shortcut().isEmpty() \
                or isinstance(widget, QLabel) and widget.buddy() is not None and "&" in widget.text():
            found.append(f"shortcut mark in {widget.text()!r}")
    return found


def every_problem(root):
    """What is wrong with ``root`` as it is laid out now, each once: ``problems``, ``squeezed``, ``shortcut_marks`` and
    the words cut in tests/test_no_clipping.py."""
    from tests.test_no_clipping import clipped
    found = [" ".join(str(part) for part in problem) for problem in problems(root) + squeezed(root)]
    found += shortcut_marks(root)
    return list(dict.fromkeys(found + clipped(root)))
