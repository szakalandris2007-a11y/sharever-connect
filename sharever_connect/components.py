"""Sharever theme, fonts and reusable, keyboard-accessible native widgets."""

import sys
import json
from pathlib import Path

from PySide6.QtCore import (
    QAbstractAnimation, QByteArray, QEasingCurve, QElapsedTimer, QEvent, QLineF, QObject, QParallelAnimationGroup,
    QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QBitmap, QColor, QCursor, QFont, QFontDatabase, QIcon, QImage, QLinearGradient, QPainter, QPalette, QPen,
    QPixmap, QRegion, QTextLayout, QTextOption,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

ASSETS = Path(__file__).with_name("assets")
TOKENS = json.loads((ASSETS / "DESIGN_TOKENS.json").read_text(encoding="utf-8"))
COLORS = TOKENS["colors"]
FONT_FAMILY = TOKENS["typography"]["desktop"]
MONO_FAMILY = TOKENS["typography"]["mono"]

# Tone names map state to color. Every tone also differs in wording, never in color alone.
TONES = {
    "success": COLORS["success"],
    "warning": COLORS["warning"],
    "error": COLORS["error"],
    "neutral": COLORS["secondary"],
    "accent": COLORS["accentHighlight"],
}

# 24 px stroke icons in the same visual language as the website (lucide-style outlines).
ICON_PATHS = {
    "Home": '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h5v-6h4v6h5V9.5"/>',
    "Worlds": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/>'
              '<path d="M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3Z"/>',
    "Hosting": '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/>'
               '<path d="M7 7.5h.01M7 16.5h.01"/>',
    "Settings": '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
    "Diagnostics": '<path d="M3 12h4l2.5-6 5 12 2.5-6h4"/>',
    "External": '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    "Expand": '<path d="m6 9 6 6 6-6"/>',
    "Collapse": '<path d="m18 15-6-6-6 6"/>',
    "Chevron": '<path d="m9 6 6 6-6 6"/>',
    "Play": '<path d="M7 4.5v15l12-7.5z" fill="currentColor"/>',
    "Plus": '<path d="M12 5v14M5 12h14"/>',
    "Check": '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    "Alert": '<path d="M12 8v5M12 16.5h.01"/><circle cx="12" cy="12" r="9"/>',
    "Copy": '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
    "Folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
    "Refresh": '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
    "Link": '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    "Storage": '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/>',
    "Info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.5h.01"/>',
    "Close": '<path d="M6 6l12 12M18 6 6 18"/>',
    "Friends": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/>'
               '<path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18.5 14.2A6.5 6.5 0 0 1 21.5 20"/>',
    "Users": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/>'
             '<path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18.5 14.2A6.5 6.5 0 0 1 21.5 20"/>',
    "Download": '<path d="M12 4v11M7 10.5l5 5 5-5"/><path d="M4 19.5h16"/>',
    "Upload": '<path d="M12 15.5V4.5M7 9l5-5 5 5"/><path d="M4 19.5h16"/>',
    "Help": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/>'
            '<path d="m5.6 5.6 3.6 3.6M14.8 14.8l3.6 3.6M18.4 5.6l-3.6 3.6M9.2 14.8l-3.6 3.6"/>',
    "Search": '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.4-4.4"/>',
    "ThumbUp": '<path d="M7 11v9H4v-9z"/><path d="M7 11l4-7a2 2 0 0 1 3 2l-1 4h5.5a2 2 0 0 1 2 2.4l-1.3 6A2 2 0 0 1 17.2 20H7"/>',
    "ThumbDown": '<path d="M7 13V4H4v9z"/><path d="M7 13l4 7a2 2 0 0 0 3-2l-1-4h5.5a2 2 0 0 0 2-2.4l-1.3-6A2 2 0 0 0 17.2 4H7"/>',
    "Heart": '<path d="M12 20s-7.5-4.6-7.5-10.1A4.4 4.4 0 0 1 12 7.2a4.4 4.4 0 0 1 7.5 2.7C19.5 15.4 12 20 12 20Z"/>',
    "Key": '<circle cx="8" cy="15" r="4"/><path d="m10.8 12.2 8.7-8.7M16.5 6.5l2.5 2.5M14 9l2 2"/>',
    "Cpu": '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/>'
           '<path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/>',
"Games": '<path d="M6 11h4M8 9v4M15 12h.01M18 10h.01"/>'
             '<path d="M17.3 5H6.7a4 4 0 0 0-4 3.6C2.6 9.4 2 14.5 2 16a3 3 0 0 0 3 3c1 0 1.5-.5 2-1l1.4-1.4'
             'A2 2 0 0 1 9.8 16h4.4a2 2 0 0 1 1.4.6L17 18c.5.5 1 1 2 1a3 3 0 0 0 3-3c0-1.5-.6-6.6-.7-7.3'
             'A4 4 0 0 0 17.3 5Z"/>',
    "News": '<path d="M4 22h16a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v16a2 2 0 0 1-2 2Zm0 0a2 2 0 0 1-2-2v-9'
            'c0-1.1.9-2 2-2h2"/><path d="M18 14h-8M15 18h-5"/><path d="M10 6h8v4h-8Z"/>',
    "Sparkle": '<path d="M12 3.5 13.8 10.2 20.5 12 13.8 13.8 12 20.5 10.2 13.8 3.5 12 10.2 10.2Z"/>',
    "Code": '<path d="m8 7-5 5 5 5M16 7l5 5-5 5M13.5 4.5l-3 15"/>',
    "Document": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
}

MARK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" fill="none" stroke="{color}" '
    'stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M16 3.5 24.5 10 16 16.5 7.5 10Z"/><path d="M7.5 15.5 16 22l8.5-6.5"/>'
    '<path d="M7.5 21 16 27.5 24.5 21" opacity="0.7"/></svg>'
)


def _render_svg(svg, size, ratio=2.0):
    image = QPixmap(int(size * ratio), int(size * ratio))
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def _icon_svg(name, color):
    stroke = COLORS.get(color, color)
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            f'stroke="{stroke}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" color="{stroke}">'
            + ICON_PATHS[name].replace("currentColor", stroke) + "</svg>")


def icon(name, color="secondary", size=20):
    return QIcon(_render_svg(_icon_svg(name, color), size))


def chevron_icon(angle=0.0, color="secondary", size=16, ratio=2.0):
    """A disclosure chevron pointing right at 0° and down at 90°."""
    image = QPixmap(int(size * ratio), int(size * ratio))
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(size / 2, size / 2)
    painter.rotate(angle)
    painter.translate(-size / 2, -size / 2)
    QSvgRenderer(QByteArray(_icon_svg("Chevron", color).encode("utf-8"))).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return QIcon(image)


def mark_pixmap(size, color=None, width=1.8):
    return _render_svg(MARK_SVG.format(color=color or COLORS["accent"], width=width), size)


def load_fonts():
    """Register the bundled Geist fonts. Falls back to Segoe UI if a file is missing."""
    families = set()
    for file in sorted((ASSETS / "fonts").glob("*.ttf")):
        font_id = QFontDatabase.addApplicationFont(str(file))
        if font_id >= 0:
            families.update(QFontDatabase.applicationFontFamilies(font_id))
    return families


def show_if(widget, on):
    """setVisible for a widget that may not have a parent yet: showing a parentless widget opens it as its own
    (white) window for a moment at launch (0.4.8), so it is only shown once it sits in a window."""
    if not on:
        widget.hide()
    elif widget.parent() is not None:
        widget.show()
    else:
        # not hidden on purpose any more: the layout it joins shows it with its window
        widget.setAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide, False)


class StrayWindowGuard(QObject):
    """A part of a page that is shown before it sits in a window would open as a window of its own for a
    moment: a small white flash on the desktop, at launch and on every refresh that rebuilds rows (0.4.8).
    Installed on the application, it keeps any such untitled plain window off the screen until it gets its
    parent. Real windows (the main window, dialogs, the splash, menus, tips) have a title or a window type."""

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.Show:
            if (obj.isWidgetType() and obj.isWindow() and obj.parent() is None and not obj.windowTitle()
                    and obj.windowType() == Qt.WindowType.Window and not isinstance(obj, QDialog)):
                obj.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        elif kind == QEvent.Type.ParentChange:
            if (obj.isWidgetType() and obj.parent() is not None
                    and obj.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)):
                obj.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
        return False


def label(text, role="body", wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    return widget


def button(text, action, kind="secondary", icon_name=None):
    widget = QPushButton(text)
    widget.setProperty("kind", kind)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon_name:
        tint = {"primary": "text", "danger": "error"}.get(kind, "text" if kind == "secondary" else "secondary")
        widget.setIcon(icon(icon_name, tint, 16))
        widget.setIconSize(QSize(16, 16))
    if action is not None:
        widget.clicked.connect(action)
    return widget


def set_shown(widget, visible):
    """Show or hide ``widget`` without ever showing it on its own: a widget with no parent yet would open as
    a small, empty window of its own for a moment (a white flash) until a layout takes it. Hidden is safe
    any time; once it has a parent it shows with it."""
    if visible and widget.parentWidget() is None:
        # Not shown now, but not "explicitly hidden" either: it shows with the parent a layout gives it.
        widget.setAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide, False)
        return
    widget.setVisible(visible)


def repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def card(kind="card", spacing=10, margins=(20, 18, 20, 18)):
    widget = QFrame()
    widget.setObjectName(kind)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return widget, layout


def divider():
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


def row(*widgets, spacing=8, stretch_at=None):
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for index, widget in enumerate(widgets):
        if widget is None:
            layout.addStretch(1)
        elif isinstance(widget, int):
            layout.addSpacing(widget)
        else:
            layout.addWidget(widget, 1 if index == stretch_at else 0)
    return layout


class Dot(QWidget):
    """A small status dot. Always shown next to words that carry the same meaning."""

    def __init__(self, tone="neutral", size=8):
        super().__init__()
        self.tone = tone
        self.setFixedSize(size, size)

    def set_tone(self, tone):
        if tone != self.tone:
            self.tone = tone
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(TONES[self.tone]))
        painter.drawEllipse(self.rect())


class Pill(QFrame):
    """Status pill: dot plus a short word, tinted by tone."""

    def __init__(self, text="", tone="neutral"):
        super().__init__()
        self.setObjectName("pill")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 3, 11, 3)
        layout.setSpacing(7)
        self.dot = Dot(tone, 6)
        self.text = label(text, "pill")
        layout.addWidget(self.dot)
        layout.addWidget(self.text)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.set(text, tone)

    def set(self, text, tone):
        self.text.setText(text)
        self.dot.set_tone(tone)
        self.setProperty("tone", tone)
        self.text.setProperty("tone", tone)
        repolish(self)
        repolish(self.text)
        self.setAccessibleName(f"Status: {text}")


class Meter(QWidget):
    """Thin horizontal bar for resource use. Value in 0..1, or None when unknown.

    Above ``warn_above`` the fill turns to the warning tone; None keeps it plain (progress, not load)."""

    def __init__(self, warn_above=0.85):
        super().__init__()
        self.value = None
        self.warn_above = warn_above
        self.setFixedHeight(5)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, value):
        self.value = None if value is None else max(0.0, min(1.0, value))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        rect = QRectF(self.rect())
        painter.setBrush(QColor(COLORS["hover"]))
        painter.drawRoundedRect(rect, 2.5, 2.5)
        if self.value:
            warn = self.warn_above is not None and self.value > self.warn_above
            fill = COLORS["warning"] if warn else COLORS["secondary"]
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(QRectF(0, 0, rect.width() * self.value, rect.height()), 2.5, 2.5)


def reduces_motion():
    """True when the player or Windows asked for less animation."""
    app = QApplication.instance()
    if app is not None and app.property("reduceMotion"):
        return True
    try:
        from .platform import system_reduces_motion
        return system_reduces_motion()
    except Exception:
        return False


# Opening and closing sections ----------------------------------------------------------------
OPEN_MS = 150
CLOSE_MS = 150
UNLIMITED = 16_777_215  # QWIDGETSIZE_MAX


class Reveal(QObject):
    """Opens and closes one widget by animating its maximum height between nothing and its full height.

    Every expanding section in Connect goes through here, so they all move alike. Each widget has its
    own Reveal and each run its own animation, so one section never moves another. Nothing fades: an
    opacity effect renders off screen and left stale frames ("ghosts") on the see-through pages.
    While it moves, the content keeps its full size and is only clipped: its layout is laid out once at
    full height and then held, so rows never squeeze into each other on the way.
    ``progress`` runs 0 (closed) to 1 (open) and drives anything that moves along, such as a chevron.
    With ``floor`` the widget never hides: it folds down to that height instead (a clamped text).
    A new request while one is moving turns it around from where it is.
    """

    progress = Signal(float)
    opened = Signal()
    closed = Signal()

    def __init__(self, widget, floor=None):
        super().__init__(widget)
        self.widget = widget
        self.floor = floor
        self.target = not widget.isHidden() if floor is None else False
        self.value = 1.0 if self.target else 0.0
        self.animation = QVariantAnimation(self)   # replaced by a fresh one for every run
        self._held = None                          # (width, height) the content is laid out at while moving

    @classmethod
    def of(cls, widget, floor=None):
        reveal = getattr(widget, "_reveal", None)
        if reveal is None:
            reveal = cls(widget, floor)
            widget._reveal = reveal
        elif floor is not None:
            reveal.floor = floor
        return reveal

    @property
    def running(self):
        return self.animation.state() == QAbstractAnimation.State.Running

    def full_height(self):
        widget = self.widget
        if widget.hasHeightForWidth() and widget.width() > 0:
            return max(widget.heightForWidth(widget.width()), 0)
        return max(widget.sizeHint().height(), 0)

    def set_open(self, open_, animate=True):
        """Open or close; returns True when it moves. Asking for the state it is heading to changes nothing."""
        open_ = bool(open_)
        if open_ == self.target and (self.running or self._settled(open_)):
            return False
        self.target = open_
        self._drop_animation()
        if not animate or not self._on_screen(open_) or reduces_motion():
            self._land(open_)
            return False
        if open_ and self.floor is None and self.widget.isHidden():
            self.value = 0.0
            self._apply(0.0)
            self.widget.show()
        self._hold()
        distance = abs((1.0 if open_ else 0.0) - self.value)
        # A new animation each run: reconfiguring a finished one emits stale values first, which flashed
        # the section fully open for a frame before it moved.
        animation = QVariantAnimation(self)
        animation.setDuration(max(1, round((OPEN_MS if open_ else CLOSE_MS) * distance)))
        animation.setStartValue(float(self.value))
        animation.setEndValue(1.0 if open_ else 0.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic if open_ else QEasingCurve.Type.InOutCubic)
        animation.valueChanged.connect(self._step)
        animation.finished.connect(lambda: self._finish(animation))
        self.animation = animation
        animation.start()
        return True

    def finish(self):
        """Jump to where a running animation is heading (tests, or a page being torn down)."""
        if self.running:
            self._drop_animation()
            self._land(self.target)

    def _drop_animation(self):
        """Stop the current run for good: a stopped animation sends nothing more, and _finish ignores any
        animation that isn't the current one."""
        old = self.animation
        if old.state() != QAbstractAnimation.State.Stopped:
            old.stop()
        old.deleteLater()
        self.animation = QVariantAnimation(self)

    def _on_screen(self, open_):
        """Nothing to watch when the page isn't showing: it just lands."""
        if self.floor is not None:
            return self.widget.isVisible()
        if open_:
            parent = self.widget.parentWidget()
            return parent is not None and parent.isVisible()
        return self.widget.isVisible()

    def _settled(self, open_):
        if self.floor is not None:
            return self.value == (1.0 if open_ else 0.0)
        return self.widget.isHidden() != open_ and self.value == (1.0 if open_ else 0.0)

    def _step(self, value):
        self.value = float(value)
        self._hold()
        self._apply(self.value)

    def _width(self):
        widget = self.widget
        if widget.width() > 1 or widget.parentWidget() is None:
            return widget.width()
        parent = widget.parentWidget()
        margins = parent.layout().contentsMargins() if parent.layout() is not None else None
        return parent.contentsRect().width() - (margins.left() + margins.right() if margins else 0)

    def _hold(self):
        """Lay the content out once at its full size and keep it there while the height moves (again only
        when the width changes): the widget clips it instead of its layout squeezing every row."""
        layout = self.widget.layout()
        if layout is None or self.floor is not None:
            return
        width = max(1, self._width())
        full = self.widget.heightForWidth(width) if self.widget.hasHeightForWidth() else -1
        if full < 0:
            full = self.widget.sizeHint().height()
        if self._held == (width, full):
            return
        self._held = (width, full)
        layout.setEnabled(True)
        layout.setGeometry(QRect(0, 0, width, full))
        layout.setEnabled(False)

    def _release(self):
        if self._held is None:
            return
        self._held = None
        layout = self.widget.layout()
        if layout is not None:
            layout.setEnabled(True)
            layout.invalidate()
            layout.activate()

    def _apply(self, value):
        full = self.full_height()
        floor = self.floor or 0
        self.widget.setMaximumHeight(max(floor, round(floor + (full - floor) * value)))
        self._settle()
        self._repaint_page()
        self.progress.emit(value)

    def _settle(self):
        """Lay out every container up to the page now, innermost first, instead of one level per event-loop
        pass: otherwise the card around the section keeps last frame's height, and its header and rows bob
        inside the spare room."""
        parent = self.widget.parentWidget()
        while parent is not None and not parent.isWindow() and parent.objectName() != "qt_scrollarea_viewport":
            if parent.layout() is not None:
                parent.layout().activate()
            parent = parent.parentWidget()

    def _repaint_page(self):
        """Whatever moved up into the space the section left is drawn again over the backdrop, every frame,
        so no stale pixels stay behind (the pages are see-through)."""
        page = self.widget.parentWidget()
        while page is not None and not page.isWindow():
            if page.objectName() == "qt_scrollarea_viewport":
                break
            page = page.parentWidget()
        (page or self.widget).update()

    def _finish(self, animation):
        if animation is self.animation and animation.endValue() == (1.0 if self.target else 0.0):
            self._land(self.target)

    def _land(self, open_):
        self.value = 1.0 if open_ else 0.0
        self._release()
        if open_:
            self.widget.setMaximumHeight(UNLIMITED)  # free to grow and shrink with its content again
            if self.floor is None:
                self.widget.show()
        elif self.floor is None:
            self.widget.hide()
            self.widget.setMaximumHeight(UNLIMITED)
        else:
            self.widget.setMaximumHeight(self.floor)
        self._repaint_page()
        self.progress.emit(self.value)
        (self.opened if open_ else self.closed).emit()


def reveal(widget, open_, animate=True, then=None):
    """Open or close ``widget`` with Connect's shared motion; ``then`` runs once it has settled there."""
    motion = Reveal.of(widget)
    motion.set_open(open_, animate)
    if then is None:
        return motion
    if motion.running:
        def done():
            motion.opened.disconnect(done)
            motion.closed.disconnect(done)
            if motion.target == bool(open_):
                QTimer.singleShot(0, widget, then)  # one more layout pass before anyone measures it
        motion.opened.connect(done)
        motion.closed.connect(done)
    else:
        QTimer.singleShot(0, widget, then)
    return motion

class Activity(QWidget):
    """Thin bar with a sweeping segment: the work is moving even when its length is unknown.

    Its timer runs only while the bar is on screen, and never when motion is reduced.
    """

    PERIOD_MS = 1600
    SEGMENT = 0.3

    def __init__(self, name="Working"):
        super().__init__()
        self.setFixedHeight(3)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(name)
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.update)
        self.static = False

    def showEvent(self, event):
        super().showEvent(event)
        self.static = reduces_motion()
        if not self.static:
            self.clock.start()
            self.timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        rect = QRectF(self.rect())
        radius = rect.height() / 2
        painter.setBrush(QColor(COLORS["hover"]))
        painter.drawRoundedRect(rect, radius, radius)
        painter.setBrush(QColor(COLORS["accent"]))
        if self.static or not self.clock.isValid():
            painter.drawRoundedRect(QRectF(0, 0, rect.width() / 2, rect.height()), radius, radius)
            return
        segment = rect.width() * self.SEGMENT
        phase = (self.clock.elapsed() % self.PERIOD_MS) / self.PERIOD_MS
        start = -segment + phase * (rect.width() + segment)
        left, right = max(0.0, start), min(rect.width(), start + segment)
        if right > left:
            painter.drawRoundedRect(QRectF(left, 0, right - left, rect.height()), radius, radius)


class Stepper(QWidget):
    """Lifecycle track. Steps before the current one are done, the current one is lit."""

    def __init__(self, steps):
        super().__init__()
        self.steps = tuple(steps)
        self.current = None
        self.tone = "success"
        self.setMinimumHeight(34)
        self.setAccessibleName("Server state")

    def set_current(self, index, tone="success"):
        self.current, self.tone = index, tone
        name = self.steps[index] if index is not None else "Stopped"
        self.setAccessibleDescription(f"Current step: {name}")
        self.update()

    def sizeHint(self):
        return QSize(400, 34)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gap = 6
        count = len(self.steps)
        width = (self.width() - gap * (count - 1)) / count
        for index, name in enumerate(self.steps):
            x = index * (width + gap)
            if self.current is None or index > self.current:
                color, text, weight = COLORS["border"], COLORS["muted"], QFont.Weight.Normal
            elif index == self.current:
                color, text, weight = TONES[self.tone], COLORS["text"], QFont.Weight.Medium
            else:
                color, text, weight = COLORS["muted"], COLORS["secondary"], QFont.Weight.Normal
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(x, 0, width, 4), 2, 2)
            font = QFont(self.font())
            font.setPixelSize(13)
            font.setWeight(weight)
            painter.setFont(font)
            painter.setPen(QColor(text))
            painter.drawText(QRectF(x, 12, width, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)


class Toggle(QCheckBox):
    """Keep normal checkbox keyboard and accessibility behavior with a switch visual."""

    def __init__(self, title):
        super().__init__()
        self.setAccessibleName(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(46, 30)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(3, 4, 40, 22)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(COLORS["accentHighlight"]), 1.5))
            painter.drawRoundedRect(track.adjusted(-2.5, -2.5, 2.5, 2.5), 13, 13)
        on = self.isChecked()
        enabled = self.isEnabled()
        painter.setPen(QPen(QColor(COLORS["accentAction"] if on else COLORS["border"]), 1))
        fill = COLORS["accentAction"] if on else COLORS["hover"]
        if self.underMouse() and enabled:
            fill = COLORS["accent"] if on else COLORS["border"]
        painter.setBrush(QColor(fill))
        painter.setOpacity(1 if enabled else 0.45)
        painter.drawRoundedRect(track, 11, 11)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#FFFFFF" if on else COLORS["secondary"]))
        painter.drawEllipse(QRectF(23 if on else 6, 7, 16, 16))


class SettingRow(QWidget):
    """Title, one line of help, and a control on the right.

    The words wrap. A wrapped QLabel's minimum height is one line unless told otherwise, so a
    short window squeezed a two-line title over its helper. Each resize gives both labels the
    height they need at their new width (heightForWidth), and the row has no fixed height.
    """

    def __init__(self, title, detail="", control=None):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label(title, "row-title", wrap=True)
        self.detail = label(detail, "small", wrap=True)
        show_if(self.detail, bool(detail))
        for text in (self.title, self.detail):
            policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            policy.setHeightForWidth(True)
            text.setSizePolicy(policy)
            # Any spare height goes under the words, never between a title and its help.
            text.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        words.addWidget(self.title)
        words.addWidget(self.detail)
        layout.addLayout(words, 1)
        self.controls = QHBoxLayout()
        self.controls.setSpacing(8)
        layout.addLayout(self.controls)
        if control is not None:
            self.add(control)
            if isinstance(control, Toggle):
                self.title.setBuddy(control)

    def add(self, control):
        self.controls.addWidget(control)
        return control

    def set_detail(self, text):
        self.detail.setText(text)
        self.detail.setVisible(bool(text))
        self.fit_words()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_words()

    def showEvent(self, event):
        super().showEvent(event)
        # The labels' style (font size) applies when they are first shown: a height worked out before that
        # used the larger default font, which left some rows a line taller than their words.
        QTimer.singleShot(0, self, self.fit_words)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.fit_words()

    def fit_words(self):
        # At resize time the labels still have their old width: work out the new one from the row.
        layout = self.layout()
        margins = layout.contentsMargins()
        controls = self.controls.sizeHint().width()
        width = self.width() - margins.left() - margins.right() - (controls + layout.spacing() if controls else 0)
        changed = False
        for text in (self.title, self.detail):
            if not (width > 0 and text.text()):
                continue
            kept = text.minimumHeight()
            text.setMinimumHeight(0)   # heightForWidth never answers less than the minimum: a row only grew
            needed = text.heightForWidth(width)
            text.setMinimumHeight(needed if needed > 0 else kept)
            changed |= text.minimumHeight() != kept
        if changed:
            self.updateGeometry()


def group(title, rows):
    """A titled settings group: small heading over one card with divided rows."""
    box = QWidget()
    outer = QVBoxLayout(box)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(8)
    heading = label(title, "group")
    heading.setContentsMargins(4, 0, 0, 0)
    outer.addWidget(heading)
    panel, layout = card(margins=(0, 2, 0, 2), spacing=0)
    for index, item in enumerate(rows):
        if index and not item.property("subrow"):   # a sub-row reads as part of the row above
            layout.addWidget(divider())
        layout.addWidget(item)
    outer.addWidget(panel)
    return box


SETTINGS_INSET = 4   # a settings card's side margin around its rows: words start 20 px in, like the account card


def fold(title, rows, expanded=False):
    """A settings group that opens and closes: a Collapsible card holding divided rows."""
    body = QWidget()
    layout = QVBoxLayout(body)
    layout.setSpacing(0)
    # Rows' words line up with every other Settings card (SETTINGS_INSET + the row's own 16 px).
    layout.setContentsMargins(SETTINGS_INSET, 0, SETTINGS_INSET, 4)
    for index, item in enumerate(rows):
        if index and not item.property("subrow"):
            layout.addWidget(divider())
        layout.addWidget(item)
    folded = Collapsible(title, body, expanded)
    body.setContentsMargins(0, 0, 0, 6)
    return folded


class HintTip(QFrame):
    """The small card a "?" opens: short text, at most 280 px wide. As a popup (a click) it closes on a click
    elsewhere or Esc; on hover it follows the pointer away."""

    def __init__(self, text, popup, parent=None):
        flags = (Qt.WindowType.Popup if popup else Qt.WindowType.ToolTip) | Qt.WindowType.FramelessWindowHint
        super().__init__(parent, flags)
        self.setObjectName("hintTip")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.popup = popup
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        words = QLabel(text)
        words.setObjectName("hintText")
        words.setWordWrap(True)
        words.setTextFormat(Qt.TextFormat.PlainText)
        words.setMaximumWidth(256)
        layout.addWidget(words)
        self.words = words

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def show_at(self, anchor):
        self.adjustSize()
        point = anchor.mapToGlobal(QPoint(anchor.width() + 6, anchor.height() // 2 - self.height() // 2))
        screen = (anchor.screen() or QApplication.primaryScreen()).availableGeometry()
        if point.x() + self.width() > screen.right():
            point.setX(anchor.mapToGlobal(QPoint(0, 0)).x() - self.width() - 6)
        point.setY(max(screen.top(), min(point.y(), screen.bottom() - self.height())))
        self.move(point)
        self.show()


class Hint(QLabel):
    """A small "?": hover for ~300 ms or click, and a short card says how long something takes or what it
    does. Doesn't rely on Qt's tooltip (which stays silent while the window isn't active)."""

    DELAY_MS = 300

    def __init__(self, text):
        super().__init__("?")
        self.tip_text = text
        self.tip = None
        self.setObjectName("hint")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedSize(16, 16)
        self.setAccessibleName("More information")
        self.setAccessibleDescription(text)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(self.DELAY_MS)
        self.timer.timeout.connect(lambda: self.open_tip(popup=False))

    def open_tip(self, popup):
        if not self.tip_text:
            return None
        self.close_tip()
        self.tip = HintTip(self.tip_text, popup, self)
        self.tip.destroyed.connect(lambda *_: setattr(self, "tip", None))
        self.tip.show_at(self)
        return self.tip

    def close_tip(self):
        if self.tip is not None:
            tip, self.tip = self.tip, None
            tip.close()

    def enterEvent(self, event):
        if self.tip is None:
            self.timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.timer.stop()
        if self.tip is not None and not self.tip.popup:
            self.close_tip()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self.timer.stop()
        if self.tip is not None and self.tip.popup:
            self.close_tip()
        else:
            self.open_tip(popup=True)
        event.accept()

    def hideEvent(self, event):
        self.timer.stop()
        self.close_tip()
        super().hideEvent(event)


def hint(text):
    """A small "?" that explains ``text`` on hover or click: how long something takes, or what it does."""
    return Hint(text)


class HintedText(QWidget):
    """Words with their "?" right after the last word, at every width.

    A "?" in a layout column of its own drifts to the far edge of a wide window, away from what it explains.
    Here the words are broken into lines by hand (QTextLayout, the same font) with room kept for the "?" glued
    to the last word, so when the words wrap the last word and the "?" go to the next line together."""

    GAP = 5
    JOINER = "⁠"   # word joiner: no line break between the last word and the room kept for the "?"

    def __init__(self, text, tip, role="small"):
        super().__init__()
        self.words = ""
        self.lines = []
        self.text_label = label("", role)
        self.text_label.setParent(self)
        self.mark = hint(tip)
        self.mark.setParent(self)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setText(text)

    def text(self):
        return self.words

    def setText(self, text):
        self.words = text or ""
        self.text_label.setAccessibleName(self.words)
        self.place()
        self.updateGeometry()

    def metrics(self):
        self.text_label.ensurePolished()
        return self.text_label.fontMetrics()

    def room(self):
        return self.GAP + self.mark.width()

    def filler(self):
        """Stand-in characters as wide as the room kept for the "?" (a little wider)."""
        return "0" * (self.room() // max(1, self.metrics().horizontalAdvance("0")) + 1)

    def split(self, width):
        """The words in lines that fit ``width``; the last one still has room for the "?" after it."""
        whole = self.words + self.JOINER + self.filler()
        layout = QTextLayout(whole, self.text_label.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        lines = []
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1, width))
            start = line.textStart()
            end = min(start + line.textLength(), len(self.words))
            if start < len(self.words):
                lines.append(self.words[start:end].rstrip())
        layout.endLayout()
        return lines or [""]

    def block_height(self, lines):
        metrics = self.metrics()
        margins = self.text_label.contentsMargins()
        return (metrics.boundingRect(QRect(0, 0, 100000, 100000), int(Qt.AlignmentFlag.AlignLeft),
                                     "\n".join(lines)).height() + margins.top() + margins.bottom())

    def place(self):
        width = self.width() if self.width() > 1 else self.sizeHint().width()
        self.lines = self.split(width)
        self.text_label.setText("\n".join(self.lines))
        height = max(self.block_height(self.lines), self.mark.height())
        self.text_label.setGeometry(0, 0, max(1, width), height)
        margins = self.text_label.contentsMargins()
        metrics = self.metrics()
        line_height = metrics.height()
        last_top = self.block_height(self.lines) - margins.bottom() - line_height
        x = margins.left() + metrics.horizontalAdvance(self.lines[-1]) + self.GAP
        y = last_top + (line_height - self.mark.height()) // 2
        self.mark.move(min(x, max(0, width - self.mark.width())), max(0, y))

    def end_of_words(self):
        """Where the last word ends, in this widget's coordinates: for layout tests."""
        margins = self.text_label.contentsMargins()
        return margins.left() + self.metrics().horizontalAdvance(self.lines[-1])

    def sizeHint(self):
        # Exactly what split() needs for one line, so the words never wrap at their own size.
        width = self.metrics().horizontalAdvance(self.words + self.JOINER + self.filler()) + 2
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):
        return QSize(min(self.sizeHint().width(), 80), self.mark.height())

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return max(self.block_height(self.split(width)), self.mark.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place()


def hinted(text, tip, role="small"):
    """``text`` with a "?" right after its last word that explains ``tip`` on hover or click."""
    return HintedText(text, tip, role)


class LinkLine(QLabel):
    """A quiet line of words that opens something: a chevron after the last word, underlined with a pointing
    hand on hover. Like every button it takes no keyboard focus, so a click never leaves it looking
    selected. Wraps in a narrow window; the chevron stays with the last word."""

    CHEVRON = " ›"   # no-break space: the chevron never starts a line on its own
    clicked = Signal()

    def __init__(self, text, tip="", role="small"):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("role", role)
        self.setProperty("link", True)
        self.setWordWrap(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip(tip)
        self.setAccessibleDescription(tip)
        self.words = ""
        self.setText(text)

    def setText(self, text):
        self.words = text or ""
        super().setText(self.words + self.CHEVRON)
        self.setAccessibleName(self.words)

    def text(self):
        return self.words

    def sizeHint(self):
        """The whole line on one row when there's room (a wrapping QLabel would ask for a narrow block)."""
        self.ensurePolished()
        margins = self.contentsMargins()
        width = self.fontMetrics().horizontalAdvance(super().text()) + margins.left() + margins.right() + 2
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):
        return QSize(min(self.sizeHint().width(), 80), self.fontMetrics().height())

    def set_hovered(self, hovered):
        font = self.font()
        font.setUnderline(hovered)
        self.setFont(font)

    def enterEvent(self, event):
        self.set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.set_hovered(False)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            return
        super().mouseReleaseEvent(event)


def link_line(text, action, tip="", role="small"):
    """A line of words that opens something when clicked (LinkLine)."""
    widget = LinkLine(text, tip, role)
    widget.clicked.connect(action)
    return widget


def css_gradient(rect, degrees):
    """A QLinearGradient laid out like CSS ``linear-gradient(<degrees>deg, ...)`` over ``rect``."""
    import math
    angle = math.radians(degrees)
    dx, dy = math.sin(angle), -math.cos(angle)
    half = (abs(rect.width() * dx) + abs(rect.height() * dy)) / 2
    centre = QPointF(rect.center())
    return QLinearGradient(centre - QPointF(dx, dy) * half, centre + QPointF(dx, dy) * half)


class Backdrop(QWidget):
    """The sharever.app page background: near-black with crimson light from two corners and fine lines.

    Painted once per size into a pixmap, so scrolling and animations above it cost nothing."""

    STOPS = ((118, "#2D0E11", 0.36), (292, "#2D0E11", 0.34))
    # Windows on some PCs shows this one exact colour as a hole (black, see-through to screen capture), and the
    # gradients below land on it along a diagonal: those pixels are nudged one step of blue, which nobody can see.
    HOLE = 0xFF0D0B0C
    NUDGED = "#0D0B0D"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.cache = QPixmap()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.cache = QPixmap()

    def render_background(self):
        ratio = self.devicePixelRatioF()
        image = QImage(self.size() * ratio, QImage.Format.Format_RGB32)
        image.setDevicePixelRatio(ratio)
        image.fill(QColor(COLORS["canvas"]))
        painter = QPainter(image)
        rect = QRectF(0, 0, self.width(), self.height())
        for degrees, color, reach in self.STOPS:
            gradient = css_gradient(rect, degrees)
            gradient.setColorAt(0, QColor(color))
            fade = QColor(color)
            fade.setAlpha(0)
            gradient.setColorAt(reach, fade)
            gradient.setColorAt(1, fade)
            painter.fillRect(rect, gradient)
        band = css_gradient(rect, 160)
        clear = QColor(COLORS["surface"])
        clear.setAlpha(0)
        band.setColorAt(0, clear)
        band.setColorAt(0.24, clear)
        lit = QColor(COLORS["surface"])
        lit.setAlpha(150)
        band.setColorAt(0.53, lit)
        band.setColorAt(0.77, clear)
        band.setColorAt(1, clear)
        painter.fillRect(rect, band)
        lines = QColor(245, 245, 247, 4)
        painter.setPen(QPen(lines, 1))
        for y in range(0, self.height(), 4):
            painter.drawLine(0, y, self.width(), y)
        painter.end()
        holes = image.createMaskFromColor(self.HOLE, Qt.MaskMode.MaskOutColor)
        if holes.size().isValid():
            image.setDevicePixelRatio(1)           # mask and fill in plain device pixels
            painter = QPainter(image)
            painter.setClipRegion(QRegion(QBitmap.fromImage(holes)))
            painter.fillRect(image.rect(), QColor(self.NUDGED))
            painter.end()
            image.setDevicePixelRatio(ratio)
        return QPixmap.fromImage(image)

    def paintEvent(self, event):
        if self.cache.isNull() or self.cache.size() != self.size() * self.devicePixelRatioF():
            self.cache = self.render_background()
        # Drawn whole at its own pixel ratio, clipped to the dirty area: a sub-rectangle at a fractional ratio
        # (150 %) goes through Qt's scaling path, which left black streaks in the window on some PCs.
        painter = QPainter(self)
        painter.setClipRect(event.rect())
        painter.drawPixmap(0, 0, self.cache)


class Collapsible(QFrame):
    """A card whose body opens from a full-width header button."""

    toggled = Signal(bool)

    def __init__(self, title, body, expanded=False):
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = button(title, None, "disclosure")
        self.header.setCheckable(True)
        self.header.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.header.setAccessibleName(title)
        self.body = body
        body.setContentsMargins(18, 4, 18, 16)
        layout.addWidget(self.header)
        layout.addWidget(body)
        self.motion = Reveal.of(body)
        self.motion.progress.connect(self._turn)
        self.header.setChecked(expanded)
        self.motion.set_open(expanded, animate=False)
        self._turn(1.0 if expanded else 0.0)
        self.header.toggled.connect(self._toggle)

    @property
    def expanded(self):
        return self.header.isChecked()

    def _toggle(self, expanded):
        self.motion.set_open(expanded)
        self.toggled.emit(expanded)

    def _turn(self, value):
        """The chevron turns from pointing right to pointing down as the body opens."""
        angle = round(90 * value)
        if angle != getattr(self, "_angle", None):
            self._angle = angle
            self.header.setIcon(chevron_icon(angle, "secondary", 16))


class CheckCircle(QWidget):
    """Step marker: an empty ring, a lit ring for the current step, or a green check that can draw itself in."""

    def __init__(self, size=20):
        super().__init__()
        self.setFixedSize(size, size)
        self.done = False
        self.current = False
        self.progress = 1.0
        self.animation = None

    def set_state(self, done, current=False, animate=False):
        newly_done = done and not self.done
        self.done, self.current = done, current and not done
        self.setAccessibleName("Done" if done else ("Current step" if self.current else "Not done"))
        if newly_done and animate and not reduces_motion():
            self.animation = QVariantAnimation(self)
            self.animation.setDuration(380)
            self.animation.setStartValue(0.0)
            self.animation.setEndValue(1.0)
            self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            self.animation.valueChanged.connect(self._advance)
            self.progress = 0.0
            self.animation.start()
        elif self.animation is None or self.animation.state() != QAbstractAnimation.State.Running:
            self.progress = 1.0
        self.update()

    def _advance(self, value):
        self.progress = float(value)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = self.width()
        rect = QRectF(1, 1, side - 2, side - 2)
        if self.done:
            painter.setPen(QPen(QColor(COLORS["success"]), 1.4))
            painter.setBrush(QColor("#0D1A12"))
            painter.drawEllipse(rect)
            points = [QPointF(side * x, side * y) for x, y in ((0.29, 0.52), (0.44, 0.67), (0.72, 0.37))]
            lengths = [QLineF(points[0], points[1]).length(), QLineF(points[1], points[2]).length()]
            left = sum(lengths) * self.progress
            painter.setPen(QPen(QColor(COLORS["success"]), max(1.6, side / 11), Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            for index, length in enumerate(lengths):
                if left <= 0:
                    break
                start, end = points[index], points[index + 1]
                share = min(1.0, left / length)
                painter.drawLine(start, start + (end - start) * share)
                left -= length
            return
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(COLORS["accentHighlight"] if self.current else COLORS["border"]),
                            1.6 if self.current else 1.2))
        painter.drawEllipse(rect)
        if self.current:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["accentHighlight"]))
            painter.drawEllipse(rect.center(), side / 6.5, side / 6.5)


TOAST_ICONS = {
    "success": ("Check", "success"),
    "info": ("Info", "text"),
    "warning": ("Alert", "warning"),
    "error": ("Alert", "error"),
}


class Toast(QFrame):
    """A small notice in the window corner: icon, title, optional line and action. Leaves on its own.

    Hovering keeps it open. It fades and slides in briefly unless motion is reduced.
    """

    closed = Signal(object)
    LIFETIME_MS = 5000
    WIDTH = 360

    def __init__(self, title, body="", tone="info", action=None, parent=None, lifetime=LIFETIME_MS):
        super().__init__(parent)
        self.setObjectName("toast")
        self.tone = tone if tone in TOAST_ICONS else "info"
        self.setProperty("tone", self.tone)
        self.title_text, self.body_text = title, body
        self.closing = False
        self.animation = None
        self.animated = not reduces_motion()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 8, 12)
        layout.setSpacing(12)
        name, color = TOAST_ICONS[self.tone]
        glyph = QLabel()
        glyph.setPixmap(icon(name, color, 20).pixmap(20, 20))
        glyph.setFixedSize(20, 20)
        layout.addWidget(glyph, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.title = label(title, "row-title", wrap=True)
        words.addWidget(self.title)
        self.body = label(body, "small", wrap=True)
        self.body.setVisible(bool(body))
        words.addWidget(self.body)
        self.action = None
        if action is not None:
            text, callback = action
            self.callback = callback
            self.action = button(text, self._act, "toast-action")
            words.addSpacing(2)
            words.addWidget(self.action, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(words, 1)
        self.close_button = QPushButton()
        self.close_button.setProperty("kind", "ghost")
        self.close_button.setIcon(icon("Close", "secondary", 14))
        self.close_button.setIconSize(QSize(14, 14))
        self.close_button.setFixedSize(26, 26)
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setAccessibleName("Dismiss notification")
        self.close_button.clicked.connect(self.dismiss)
        layout.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        self.setFixedWidth(self.WIDTH)
        self.setAccessibleName(f"{title}. {body}" if body else title)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(lifetime)
        self.timer.timeout.connect(self.dismiss)

    def _act(self):
        try:
            self.callback()
        finally:
            self.dismiss()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.timer.stop()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if not self.closing:
            self.timer.start()

    def _animate(self, start_opacity, end_opacity, start_pos, end_pos, finished=None):
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(start_opacity)
        self.setGraphicsEffect(effect)
        group = QParallelAnimationGroup(self)
        fade = QPropertyAnimation(effect, b"opacity", group)
        fade.setDuration(150)
        fade.setStartValue(start_opacity)
        fade.setEndValue(end_opacity)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.addAnimation(fade)
        slide = QPropertyAnimation(self, b"pos", group)
        slide.setDuration(150)
        slide.setStartValue(start_pos)
        slide.setEndValue(end_pos)
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.addAnimation(slide)
        group.finished.connect(finished or (lambda: self.setGraphicsEffect(None)))
        self.animation = group
        group.start()

    def appear(self, position):
        """Show at ``position`` (sliding up a little from below unless motion is reduced)."""
        self.show()
        self.raise_()
        self.timer.start()
        if self.animated:
            self._animate(0.0, 1.0, position + QPoint(0, 12), position)
        else:
            self.move(position)

    def place(self, position):
        if self.animation is not None and self.animation.state() == QAbstractAnimation.State.Running \
                and not self.closing:
            self.animation.stop()
            self.setGraphicsEffect(None)
        self.move(position)

    def dismiss(self):
        if self.closing:
            return
        self.closing = True
        self.timer.stop()
        self.closed.emit(self)
        if self.animated and self.isVisible():
            if self.animation is not None:
                self.animation.stop()
            self._animate(1.0, 0.0, self.pos(), self.pos() + QPoint(0, 8), self._finish)
        else:
            self._finish()

    def _finish(self):
        self.hide()
        self.deleteLater()


class ToastHost(QObject):
    """Stacks up to three toasts in the bottom-right corner of ``area``, newest at the bottom."""

    MAX = 3
    MARGIN = 20
    GAP = 10

    def __init__(self, area):
        super().__init__(area)
        self.area = area
        self.toasts = []
        area.installEventFilter(self)

    def show(self, title, body="", tone="info", action=None, lifetime=Toast.LIFETIME_MS):
        toast = Toast(title, body, tone, action, self.area, lifetime)
        toast.closed.connect(self._closed)
        self.toasts.append(toast)
        while len(self.toasts) > self.MAX:
            self.toasts[0].dismiss()
        toast.adjustSize()
        self._layout(toast)
        return toast

    def _closed(self, toast):
        if toast in self.toasts:
            self.toasts.remove(toast)
            self._layout()

    def _layout(self, new=None):
        bottom = self.area.height() - self.MARGIN
        for toast in reversed(self.toasts):
            height = toast.heightForWidth(Toast.WIDTH) if toast.hasHeightForWidth() else -1
            height = max(height, toast.sizeHint().height())
            toast.resize(Toast.WIDTH, height)
            bottom -= height
            position = QPoint(max(self.MARGIN, self.area.width() - self.MARGIN - Toast.WIDTH), bottom)
            if toast is new:
                toast.appear(position)
            else:
                toast.place(position)
                toast.raise_()
            bottom -= self.GAP

    def clear(self):
        for toast in list(self.toasts):
            toast.dismiss()

    def eventFilter(self, watched, event):
        if watched is self.area and event.type() == QEvent.Type.Resize:
            self._layout()
        return False


def dark_title_bar(widget):
    """Ask Windows (10 1809+/11) for a dark title bar on a top-level window; harmless elsewhere."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        hwnd = int(widget.winId())
        value = ctypes.c_int(1)
        for attribute in (20, 19):   # DWMWA_USE_IMMERSIVE_DARK_MODE, and its pre-20H1 number
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value),
                                                          ctypes.sizeof(value)) == 0:
                return True
    except (AttributeError, OSError, ValueError):
        pass
    return False


class Skeleton(QWidget):
    """Placeholder rows while a list loads (0.4.8): the same height as the real rows, so nothing jumps when
    the data arrives. A soft shimmer moves over them unless motion is reduced."""

    ROW = 74

    def __init__(self, rows=3, name="Loading", parent=None):
        super().__init__(parent)
        self.rows = rows
        self.setFixedHeight(rows * self.ROW)
        self.setAccessibleName(name)
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.update)

    def showEvent(self, event):
        super().showEvent(event)
        self.clock.start()
        if not reduces_motion():
            self.timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        base = QColor(COLORS["elevated"])
        light = QColor(COLORS["border"])
        width = self.width()
        phase = (self.clock.elapsed() % 1400) / 1400 if self.timer.isActive() else -1
        for row in range(self.rows):
            top = row * self.ROW
            bars = ((20, top + 15, 44, 44, 10), (78, top + 20, min(220, width * 0.3), 13, 6),
                    (78, top + 42, min(150, width * 0.2), 11, 5), (width - 140, top + 21, 120, 32, 8))
            for x, y, w, h, radius in bars:
                if x < 0 or w <= 0:
                    continue
                rect = QRectF(x, y, w, h)
                if phase >= 0:
                    gradient = QLinearGradient(width * (phase * 1.6 - 0.3), 0, width * (phase * 1.6 - 0.1), 0)
                    gradient.setColorAt(0, base)
                    gradient.setColorAt(0.5, light)
                    gradient.setColorAt(1, base)
                    painter.setBrush(gradient)
                else:
                    painter.setBrush(base)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(rect, radius, radius)


class Dialog(QDialog):
    """Styled modal with a title, explanation, custom body and an action row."""

    def __init__(self, parent, title, detail="", *, confirm="OK", cancel="Cancel", destructive=False):
        super().__init__(parent)
        self.setWindowTitle("Sharever Connect")
        self.setModal(True)
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)
        self.heading = heading = label(title, "dialog-title", wrap=True)
        layout.addWidget(heading)
        self.detail = label(detail, "muted", wrap=True)
        show_if(self.detail, bool(detail))
        layout.addWidget(self.detail)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        layout.addLayout(self.body)
        self.actions = actions = QHBoxLayout()
        actions.addStretch()
        self.cancel_button = None
        if cancel:
            self.cancel_button = button(cancel, self.reject)
            actions.addWidget(self.cancel_button)
        self.confirm_button = button(confirm, self.accept, "danger" if destructive else "primary")
        self.confirm_button.setDefault(not destructive)
        actions.addWidget(self.confirm_button)
        layout.addSpacing(4)
        layout.addLayout(actions)
        try:
            from .platform import set_dark_caption
            set_dark_caption(self)
        except Exception:
            pass

    MAX_WIDTH = 560

    def showEvent(self, event):
        dark_title_bar(self)   # no white title bar over a dark dialog
        super().showEvent(event)
        self.fit()

    def fit(self):
        """As wide as the words need up to MAX_WIDTH, exactly as tall as the content at that width (no empty
        band under the buttons), and never taller than 90% of the screen."""
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        layout = self.layout()
        width = max(self.minimumWidth(), min(max(self.width(), layout.sizeHint().width()), self.MAX_WIDTH,
                                             int(screen.width() * 0.9)))
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.totalSizeHint().height()
        height = max(height, layout.totalMinimumSize().height())
        self.resize(width, min(height, int(screen.height() * 0.9)))


def confirm(parent, title, detail, action, *, destructive=False):
    return Dialog(parent, title, detail, confirm=action, destructive=destructive).exec() == QDialog.DialogCode.Accepted


def dialog(parent, title, detail, *, warning=False):
    box = QMessageBox(parent)
    box.setWindowTitle("Sharever Connect")
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(title)
    box.setInformativeText(detail)
    if warning:
        box.setIcon(QMessageBox.Icon.Warning)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()


def line_edit(placeholder=""):
    widget = QLineEdit()
    widget.setPlaceholderText(placeholder)
    return widget


class HoverGuard(QObject):
    """Keeps buttons from looking hovered after the pointer has gone.

    Qt only clears a widget's hover state on a Leave event. A button that is hidden, covered by a
    dialog or menu, or moved out from under the pointer (a page switch, a collapsing section) gets
    none, and keeps its hover color until something else is clicked. When a button is hidden or a
    window becomes active again, its hover state is set from where the pointer really is."""

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.Polish and isinstance(watched, QAbstractButton) and not takes_focus(watched):
            # A click never leaves a button looking selected: buttons don't take keyboard focus. Text
            # fields and dialogs' own buttons (Enter and Esc) still do.
            watched.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if kind == QEvent.Type.Hide and isinstance(watched, QAbstractButton):
            _set_hover(watched, False)
        elif (kind in (QEvent.Type.Move, QEvent.Type.Resize) and isinstance(watched, QAbstractButton)
              and watched.testAttribute(Qt.WidgetAttribute.WA_UnderMouse)):
            # Moved by a layout or an animation: hovered only if the pointer is still over it.
            _set_hover(watched, watched.rect().contains(watched.mapFromGlobal(QCursor.pos())))
        elif (kind in (QEvent.Type.WindowActivate, QEvent.Type.Show) and isinstance(watched, QWidget)
              and watched.isWindow()):
            QTimer.singleShot(0, watched, lambda: sync_hover(watched))
        return False


def takes_focus(button):
    """Buttons in dialogs keep focus, so Enter picks the default one; every other button never takes it."""
    return isinstance(button.window(), QDialog)


def _set_hover(widget, inside):
    if widget.testAttribute(Qt.WidgetAttribute.WA_UnderMouse) != inside:
        widget.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, inside)
        widget.update()


def sync_hover(window):
    """Match every button's hover state in ``window`` to the pointer's real position."""
    position = QCursor.pos()
    for control in window.findChildren(QAbstractButton):
        inside = (control.isVisible() and control.isEnabled()
                  and control.rect().contains(control.mapFromGlobal(position)))
        if not inside:
            _set_hover(control, False)


def apply_theme(app):
    """Once per app: a second call would restyle every widget alive (60 s in the test suite, K4 0.4.9)."""
    if app.property("sharever.themed"):
        return
    c = COLORS
    if not any(isinstance(child, HoverGuard) for child in app.children()):
        app.installEventFilter(HoverGuard(app))
    families = load_fonts()
    family = FONT_FAMILY if FONT_FAMILY in families else "Segoe UI"
    mono = MONO_FAMILY if MONO_FAMILY in families else "Consolas"
    app.setStyle("Fusion")
    font = QFont(family)
    font.setPixelSize(14)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, color in {
        roles.Window: "canvas", roles.Base: "surface", roles.AlternateBase: "elevated",
        roles.WindowText: "text", roles.Text: "text", roles.ButtonText: "text",
        roles.Button: "elevated", roles.Highlight: "accentAction", roles.HighlightedText: "text",
        roles.ToolTipBase: "elevated", roles.ToolTipText: "text", roles.PlaceholderText: "muted",
        roles.Link: "secondary",
    }.items():
        palette.setColor(role, QColor(c[color]))
    app.setPalette(palette)
    app.setStyleSheet(f"""
      QMainWindow, QDialog, QMessageBox {{ background: {c['canvas']}; }}
      QDialog {{ background: {c['elevated']}; }}
      QLabel {{ color: {c['text']}; background: transparent; }}
      QLabel[role="title"] {{ font-size: 24px; font-weight: 600; }}
      QLabel[role="hero"] {{ font-size: 26px; font-weight: 600; }}
      QLabel[role="dialog-title"] {{ font-size: 18px; font-weight: 600; }}
      QLabel[role="section"] {{ font-size: 16px; font-weight: 600; }}
      QLabel[role="row-title"] {{ font-size: 14px; font-weight: 500; }}
      QLabel[role="value"] {{ font-size: 18px; font-weight: 500; }}
      QLabel[role="muted"] {{ color: {c['secondary']}; font-size: 14px; }}
      QLabel[role="small"] {{ color: {c['subtle']}; font-size: 12px; }}
      QLabel[role="caption"] {{ color: {c['subtle']}; font-size: 12px; }}
      QLabel[link="true"]:hover {{ color: {c['text']}; }}
      QLabel[role="group"] {{ color: {c['secondary']}; font-size: 12px; font-weight: 500; }}
      QLabel[role="mono"] {{ font-family: "{mono}"; font-size: 12px; color: {c['text']}; }}
      QLabel[role="code"] {{ font-family: "{mono}"; font-size: 34px; font-weight: 500; letter-spacing: 4px; }}
      QLabel[role="wordmark"] {{ font-size: 17px; font-weight: 600; }}
      QLabel[role="badge"] {{ color: {c['secondary']}; font-size: 10px; font-weight: 500;
        border: 1px solid {c['border']}; border-radius: 6px; padding: 1px 6px; }}
      QLabel[role="tag"] {{ color: {c['accentHighlight']}; font-size: 12px; font-weight: 600;
        background: {c['hover']}; border: 1px solid {c['border']}; border-radius: 10px; }}
      QLabel[role="error"] {{ color: {c['error']}; }}
      QLabel[role="success-small"] {{ color: {c['success']}; font-size: 12px; }}
      QLabel[role="warning-small"] {{ color: {c['warning']}; font-size: 12px; }}
      QLabel[role="pill"] {{ font-size: 12px; font-weight: 500; }}
      QLabel[role="pill"][tone="success"] {{ color: {c['success']}; }}
      QLabel[role="pill"][tone="warning"] {{ color: {c['warning']}; }}
      QLabel[role="pill"][tone="error"] {{ color: {c['error']}; }}
      QLabel[role="pill"][tone="neutral"] {{ color: {c['secondary']}; }}
      QLabel[role="pill"][tone="accent"] {{ color: {c['accentHighlight']}; }}
      QFrame#pill {{ border: 1px solid {c['border']}; border-radius: 12px; background: transparent; }}
      QFrame#pill[tone="success"] {{ border-color: #24513A; background: #0D1A12; }}
      QFrame#pill[tone="warning"] {{ border-color: #5A4614; background: #1A150A; }}
      QFrame#pill[tone="error"] {{ border-color: #5C2A2A; background: #1C0F10; }}
      QWidget#sidebar {{ background: rgba(16, 16, 18, 0.78); border-right: 1px solid {c['border']}; }}
      QFrame#card {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #18181B, stop:0.45 #111113,
        stop:1 #150F11); border: 1px solid {c['border']}; border-top-color: #34343A; border-radius: 14px; }}
      QLabel#hint {{ color: {c['secondary']}; font-size: 10px; font-weight: 600; border: 1px solid {c['border']};
        border-radius: 8px; background: {c['elevated']}; }}
      QLabel#hint:hover {{ color: {c['text']}; border-color: {c['secondary']}; }}
      QPushButton#account {{ background: transparent; border: 1px solid transparent; border-radius: 12px;
        padding: 0; text-align: left; }}
      QPushButton#account:hover {{ background: {c['hover']}; }}
      QMenu {{ background: {c['elevated']}; border: 1px solid {c['border']}; border-radius: 10px; padding: 6px; }}
      QMenu::item {{ padding: 7px 14px 7px 10px; border-radius: 7px; color: {c['text']}; }}
      QMenu::item:selected {{ background: {c['hover']}; }}
      QMenu::item:disabled {{ color: {c['muted']}; }}
      QMenu::separator {{ height: 1px; background: {c['hover']}; margin: 5px 6px; }}
      QMenu::indicator {{ width: 14px; height: 14px; }}
      QFrame#hero {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {c['elevated']}, stop:1 {c['surface']});
        border: 1px solid #3A2226; border-radius: 16px; }}
      QFrame#notice {{ background: #1A150A; border: 1px solid #5A4614; border-radius: 12px; }}
      QFrame#problem {{ background: #1C0F10; border: 1px solid #5C2A2A; border-radius: 12px; }}
      QFrame#divider {{ background: {c['hover']}; border: 0; }}
      QFrame#toast {{ background: {c['elevated']}; border: 1px solid {c['border']}; border-radius: 12px; }}
      QFrame#toast[tone="success"] {{ border-color: #24513A; }}
      QFrame#toast[tone="warning"] {{ border-color: #5A4614; }}
      QFrame#toast[tone="error"] {{ border-color: #5C2A2A; }}
      QFrame#setup {{ background: {c['surface']}; border: 1px solid #3A2226; border-radius: 14px; }}
      QFrame#guide {{ background: {c['elevated']}; border: 1px solid {c['border']}; border-radius: 18px; }}
      QLabel[role="guide-title"] {{ font-size: 22px; font-weight: 600; }}
      QLabel[role="step"] {{ color: {c['secondary']}; font-size: 12px; }}
      QLabel[role="step"][current="true"] {{ color: {c['text']}; font-weight: 500; }}
      QFrame#option {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 14px; }}
      QFrame#option[hover="true"] {{ border-color: #5C2A2A; background: {c['elevated']}; }}
      QFrame#reassure {{ background: {c['elevated']}; border: 1px solid {c['hover']}; border-radius: 12px; }}
      QLabel[role="eyebrow"] {{ color: {c['accentHighlight']}; font-size: 11px; font-weight: 600; letter-spacing: 2px; }}
      QLabel[role="chip"] {{ color: {c['text']}; font-size: 12px; font-weight: 500; background: {c['hover']};
        border: 1px solid {c['border']}; border-radius: 11px; padding: 3px 11px; }}
      QFrame#invite {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 9px; }}
      QPushButton {{
        color: {c['text']}; background: {c['hover']}; border: 1px solid {c['border']};
        border-radius: 10px; padding: 8px 14px; min-height: 20px; font-size: 13px; font-weight: 500;
      }}
      QPushButton:hover {{ background: #232328; border-color: #3A3A41; }}
      QPushButton:pressed {{ background: {c['elevated']}; }}
      QPushButton:disabled {{ color: {c['muted']}; background: {c['elevated']}; border-color: {c['hover']}; }}
      QPushButton[kind="primary"] {{ background: {c['accentAction']}; border-color: {c['accentAction']}; color: #FFFFFF; }}
      QPushButton[kind="primary"]:hover {{ background: #DB3646; border-color: {c['accentHighlight']}; }}
      QPushButton[kind="primary"]:pressed {{ background: #B32938; }}
      QPushButton[kind="primary"]:disabled {{ background: #3A2226; border-color: #3A2226; color: #B9A3A6; }}
      QPushButton[kind="danger"] {{ background: #8E1F2B; border-color: #A8323E; color: #FFFFFF; }}
      QPushButton[kind="danger"]:hover {{ background: #A8323E; }}
      QPushButton[kind="danger"]:disabled {{ background: #2A1518; border-color: #2A1518; color: #8A6A6E; }}
      QPushButton[kind="ghost"], QPushButton[kind="nav"], QPushButton[kind="link"],
      QPushButton[kind="quiet-danger"], QPushButton[kind="disclosure"] {{
        background: transparent; border-color: transparent; text-align: left;
      }}
      QPushButton[kind="ghost"] {{ color: {c['secondary']}; }}
      QPushButton[kind="toast-action"] {{ background: transparent; border-color: transparent; color: {c['accentHighlight']};
        padding: 0; min-height: 0; text-align: left; font-weight: 600; }}
      QPushButton[kind="toast-action"]:hover {{ color: {c['text']}; }}
      QPushButton[kind="ghost"]:hover {{ background: {c['hover']}; color: {c['text']}; }}
      QPushButton[kind="link"] {{ color: {c['secondary']}; padding: 2px 0; min-height: 0; }}
      QPushButton[kind="link"]:hover {{ color: {c['text']}; }}
      QPushButton[kind="quiet-danger"] {{ color: {c['error']}; padding: 2px 0; min-height: 0; font-weight: 400; }}
      QPushButton[kind="quiet-danger"]:hover {{ color: #FCA5A5; }}
      QPushButton[kind="disclosure"] {{ color: {c['secondary']}; padding: 13px 18px; border-radius: 14px; }}
      QPushButton[kind="disclosure"]:hover {{ color: {c['text']}; }}
      QPushButton[kind="nav"] {{ color: {c['secondary']}; padding: 9px 10px; font-size: 14px; font-weight: 400; }}
      QPushButton[kind="nav"]:hover {{ background: {c['hover']}; color: {c['text']}; }}
      QPushButton[kind="nav"]:checked {{ color: {c['text']}; background: {c['elevated']}; font-weight: 500;
        border-left: 2px solid {c['accent']}; border-top-left-radius: 2px; border-bottom-left-radius: 2px; }}
      QPushButton[compact="true"] {{ text-align: center; padding-left: 3px; padding-right: 3px; }}
      QLineEdit {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 9px;
        padding: 9px 12px; font-size: 14px; color: {c['text']}; }}
      QLineEdit:focus {{ border: 1px solid {c['accentHighlight']}; }}
      QPlainTextEdit {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 9px;
        padding: 6px 8px; font-size: 14px; color: {c['text']}; }}
      QPlainTextEdit:focus {{ border: 1px solid {c['accentHighlight']}; }}
      QComboBox {{ background: {c['hover']}; border: 1px solid {c['border']}; border-radius: 9px; padding: 7px 12px; }}
      QComboBox QAbstractItemView {{ background: {c['elevated']}; border: 1px solid {c['border']};
        selection-background-color: {c['hover']}; }}
      QCheckBox {{ spacing: 10px; }}
      QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 2px solid {c['secondary']};
        background: {c['elevated']}; }}
      QCheckBox::indicator:hover {{ border-color: {c['text']}; }}
      QCheckBox::indicator:checked {{ background: {c['accentAction']}; border-color: {c['accentAction']};
        image: url("{(ASSETS / "check.svg").as_posix()}"); }}
      QCheckBox::indicator:disabled {{ border-color: {c['muted']}; background: {c['surface']}; }}
      QProgressBar {{ border: 0; border-radius: 3px; background: {c['hover']}; max-height: 6px; color: transparent; }}
      QProgressBar::chunk {{ border-radius: 3px; background: {c['accent']}; }}
      QScrollArea {{ background: transparent; border: 0; }}
      QWidget#page {{ background: transparent; }}
      QScrollBar:vertical {{ width: 9px; background: transparent; margin: 3px 1px; }}
      QScrollBar::handle:vertical {{ background: {c['border']}; min-height: 32px; border-radius: 3px; }}
      QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
      QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
      QFrame#hintTip {{ background: {c['elevated']}; border: 1px solid {c['border']}; border-radius: 10px; }}
      QLabel#hintText {{ color: {c['text']}; font-size: 13px; background: transparent; }}
      QToolTip {{ background: {c['elevated']}; color: {c['text']}; border: 1px solid {c['border']};
        padding: 6px 8px; border-radius: 6px; font-size: 12px; }}
      QMenu {{ background: {c['elevated']}; color: {c['text']}; border: 1px solid {c['border']}; padding: 5px; }}
      QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: 6px; }}
      QMenu::item:selected {{ background: {c['hover']}; }}
      QMenu::item:disabled {{ color: {c['secondary']}; }}
      QMenu::separator {{ height: 1px; background: {c['border']}; margin: 4px 6px; }}
    """)
    app.setProperty("sharever.themed", True)
