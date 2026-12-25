"""Sharever theme, fonts and reusable, keyboard-accessible native widgets."""

import contextlib
import functools
import logging
import math
import os
import random
import sys
import json
from pathlib import Path

import shiboken6

import time

from PySide6.QtCore import (
    QAbstractAnimation, QByteArray, QEasingCurve, QElapsedTimer, QEvent, QLineF, QObject, QParallelAnimationGroup,
    QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QBitmap, QColor, QCursor, QFont, QFontDatabase, QFontMetricsF, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPalette, QPen,
    QRadialGradient,
    QPixmap, QRegion, QTextLayout, QTextOption,
)
from PySide6.QtSvg import QSvgRenderer

from .plain_buttons import QCheckBox, QPushButton
from .theme import SoftButton
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractScrollArea, QAbstractSpinBox, QApplication, QBoxLayout, QComboBox, QDialog, QFrame,
    QGraphicsOpacityEffect, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea, QSizePolicy, QSpacerItem, QTextEdit, QVBoxLayout,
    QWidget,
)

from .painting import ends_painters
from .layouts import layout_at, space_at, widget_at

ASSETS = Path(__file__).with_name("assets")
TOKENS = json.loads((ASSETS / "DESIGN_TOKENS.json").read_text(encoding="utf-8"))
COLORS = TOKENS["colors"]
FONT_FAMILY = TOKENS["typography"]["desktop"]
MONO_FAMILY = TOKENS["typography"]["mono"]
# Durations (ms) every animation takes from: quick (sections, toasts, scrolling), fade (window and splash),
# step (the setup guide's pages), celebrate (a step done), pulse (waiting), sweep (an activity bar).
MOTION = {key: value for key, value in TOKENS["motion"].items() if key != "easing"}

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
    "Back": '<path d="M19 12H5"/><path d="m11 18-6-6 6-6"/>',
    "Home": '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h5v-6h4v6h5V9.5"/>',
    "Worlds": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/>'
              '<path d="M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3Z"/>',
    "Hosting": '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/>'
               '<path d="M7 7.5h.01M7 16.5h.01"/>',
    "Settings": '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
    "Diagnostics": '<path d="M3 12h4l2.5-6 5 12 2.5-6h4"/>',
    "External": '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    "Expand": '<path d="m6 9 6 6 6-6"/>',
    "More": '<circle cx="5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="19" cy="12" r="1.4"/>',
    "Collapse": '<path d="m18 15-6-6-6 6"/>',
    "Chevron": '<path d="m9 6 6 6-6 6"/>',
    "Flag": '<path d="M5 21V4M5 4c3-1.6 5.5-.4 7.5.6S16.5 6 19 4.8v9c-2.5 1.2-4.5.8-6.5-.2S8 12 5 13.6"/>',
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
    "CloudDownload": '<path d="M12 12v9"/><path d="m8 17 4 4 4-4"/>'
                     '<path d="M4.4 15.9A7 7 0 1 1 15.7 8h1.8a4.5 4.5 0 0 1 2.5 8.2"/>',
    "Rocket": '<path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/>'
              '<path d="m12 15-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z"/>'
              '<path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0"/><path d="M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5"/>',
    "Upload": '<path d="M12 15.5V4.5M7 9l5-5 5 5"/><path d="M4 19.5h16"/>',
    "Help": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/>'
            '<path d="m5.6 5.6 3.6 3.6M14.8 14.8l3.6 3.6M18.4 5.6l-3.6 3.6M9.2 14.8l-3.6 3.6"/>',
    "Search": '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.4-4.4"/>',
    "Menu": '<path d="M4 7h16M4 12h16M4 17h16"/>',
    "FullScreen": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    "LeaveFullScreen": '<path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/>',
    "Save": '<path d="M5 4h11l3 3v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1z"/><path d="M8 4v5h7V4M8 20v-6h8v6"/>',
    "Stop": '<rect x="6.5" y="6.5" width="11" height="11" rx="2"/>',
    "Moon": '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5Z"/>',
    "Shield": '<path d="M12 3 5 6v6c0 4.5 3 7.5 7 9 4-1.5 7-4.5 7-9V6z"/>',
    "Box": '<path d="M4 8 12 4l8 4v8l-8 4-8-4z"/><path d="M4 8l8 4 8-4M12 12v8"/>',
    "Clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "Puzzle": '<path d="M9 4h3a2 2 0 1 1 4 0h3v4a2 2 0 1 1 0 4v4h-4a2 2 0 1 0-4 0H6v-4a2 2 0 1 0 0-4V4z"/>',
    # New world's setting categories (20 Dec)
    "Egg": '<path d="M12 21.5c3.9 0 6.5-2.9 6.5-6.8C18.5 9.6 15.4 2.5 12 2.5S5.5 9.6 5.5 14.7c0 3.9 2.6 6.8 6.5 6.8z"/>',
    "Paw": '<circle cx="7.5" cy="8" r="1.8"/><circle cx="12" cy="5.5" r="1.8"/><circle cx="16.5" cy="8" r="1.8"/>'
           '<circle cx="19" cy="12.5" r="1.6"/><path d="M8 18.5c0-3 1.8-5.5 4-5.5s4 2.5 4 5.5c0 1.6-1.3 2.5-2.6 2'
           '-1-.3-1.8-.3-2.8 0C9.3 21 8 20.1 8 18.5z"/>',
    "Book": '<path d="M5 4.5A1.5 1.5 0 0 1 6.5 3H19v15H6.5A1.5 1.5 0 0 0 5 19.5z"/><path d="M5 19.5A1.5 1.5 0 0 0 '
            '6.5 21H19v-3"/><path d="M9 7h6"/>',
    "Chart": '<path d="M4 4v16h16"/><path d="M8 16v-4"/><path d="M12 16V8"/><path d="M16 16v-6"/>',
    "Eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z"/><circle cx="12" cy="12" r="3"/>',
    "Hammer": '<path d="m14 10-9.5 9.5a1.8 1.8 0 0 1-2.5-2.5L11.5 7.5"/><path d="m10 6 3-3 8 8-3 3-2-2-2 2-6-6z"/>',
    "Globe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a14 14 0 0 1 0 18a14 14 0 0 1 0-18z"/>',
    "Chat": '<path d="M4 5h16v11H9l-5 4z"/>',
    "Lock": '<rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
    "Activity": '<path d="M3 12h4l3-7 4 14 3-7h4"/>',
    "Bell": '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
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


@ends_painters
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
    """``name`` from Windows' icon font (Segoe Fluent Icons; the drawn outlines where a PC has none)."""
    from .theme import glyph_pixmap
    pixmap = glyph_pixmap(name, COLORS.get(color, color), size)
    return QIcon(pixmap if pixmap is not None else _render_svg(_icon_svg(name, color), size))


def icon_pixmap(name, color="secondary", size=20):
    from .theme import glyph_pixmap
    pixmap = glyph_pixmap(name, COLORS.get(color, color), size)
    return pixmap if pixmap is not None else _render_svg(_icon_svg(name, color), size)


@ends_painters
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
    painter.drawPixmap(QPointF(0, 0), icon_pixmap("Chevron", color, size))
    painter.end()
    return QIcon(image)


@ends_painters
def bell_icon(unread=False, size=21, ratio=2.0):
    """The top bar's bell; a small crimson dot on it while there are notifications not yet looked at."""
    image = QPixmap(int(size * ratio), int(size * ratio))
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.drawPixmap(QPointF(0, 0), icon_pixmap("Bell", "text" if unread else "secondary", size))
    if unread:
        painter.setPen(QPen(QColor(COLORS["canvas"]), 1.5))
        painter.setBrush(QColor(COLORS["accentHighlight"]))
        painter.drawEllipse(QRectF(size * 0.6, size * 0.06, size * 0.34, size * 0.34))
    painter.end()
    return QIcon(image)


def mark_pixmap(size, color=None, width=1.8):
    return _render_svg(MARK_SVG.format(color=color or COLORS["accent"], width=width), size)


# Every UI text tries these in order (Mossort's type, redesign plan): Segoe UI Variable (Windows 11; Segoe UI
# on Windows 10), then the emoji (🦖 🦕 ☕) and symbols (✓ ❄). Without the last two a character shows as a box.
FALLBACK_FAMILIES = ("Segoe UI", "Segoe UI Emoji", "Segoe UI Symbol")
SYSTEM_FONT_FILES = {"Segoe UI Variable": "SegUIVar.ttf", "Segoe UI": "segoeui.ttf", "Segoe UI Emoji": "seguiemj.ttf",
                     "Segoe UI Symbol": "seguisym.ttf", "Segoe Fluent Icons": "SegoeIcons.ttf",
                     "Segoe MDL2 Assets": "segmdl2.ttf"}


def load_fonts():
    """Windows' Segoe fonts (words, emoji, symbols and the icon font), registered where the platform doesn't
    list them itself (Qt's offscreen platform, used for screenshots and tests, lists no system fonts at all)."""
    families = set()
    known = set(QFontDatabase.families())
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for family, name in SYSTEM_FONT_FILES.items():
        if family in known:
            families.add(family)
            continue
        if (fonts / name).is_file():
            font_id = QFontDatabase.addApplicationFont(str(fonts / name))
            if font_id >= 0:
                families.update(QFontDatabase.applicationFontFamilies(font_id))
    return families


def ui_families(families=None):
    """The chain every UI font uses: Segoe UI Variable (where Windows has it), then FALLBACK_FAMILIES."""
    families = set(QFontDatabase.families()) if families is None else families
    first = [FONT_FAMILY] if FONT_FAMILY in families else []
    return first + [name for name in FALLBACK_FAMILIES if name not in first]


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


from .frame_clock import ClockAnimation  # noqa: E402  (ticks at the display's refresh rate)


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
        elif kind == QEvent.Type.Polish and isinstance(obj, QLabel):
            narrow_label(obj)
        return False


def narrow_label(widget):
    """No label ever needs more width than it gets (after the build9 crash): a QLabel's minimum width is its
    whole text, or its longest word when it wraps, so one long name or path from real data made the page wider
    than the window. With a minimum of 1 the layout can always fit it; OneLine and Words make such text end in
    "…" or wrap where it should. A label given a width of its own keeps it."""
    if widget.minimumWidth() == 0 and widget.maximumWidth() >= QWIDGETSIZE_MAX:
        widget.setMinimumWidth(1)


QWIDGETSIZE_MAX = (1 << 24) - 1


def install_guard(app):
    """The application's one StrayWindowGuard (it also keeps labels from widening pages); safe to call again."""
    guard = getattr(app, "_sharever_guard", None)
    if guard is None:
        from .app_guard import app_guard
        guard = StrayWindowGuard(app)
        app_guard(app).add("stray", guard)   # the app's one filter (app_guard): one Python call per event
        app._sharever_guard = guard
        from . import pop
        pop.install(app)   # hover grows a control a little, a click pops it (build9 feedback)
        from .app_guard import BackGuard
        app_guard(app).add("back", BackGuard())   # the mouse's side buttons: one page back or forward
    return guard


LONG_RUN = 24   # a run of letters this long with no space gets places where it may break


def plain_tip(text):
    """A tooltip for text from elsewhere (a list name, a server line): Qt draws a tooltip that looks like HTML as
    HTML, so such text is escaped and shows exactly as written (22 Dec review)."""
    text = text or ""
    from PySide6.QtGui import Qt as _QtGui
    return _QtGui.convertFromPlainText(text) if _QtGui.mightBeRichText(text) else text


def tip_words(tip):
    """The words of a tooltip as plain text: undoes plain_tip, so a tooltip shown again on a label or as
    another tooltip is never escaped twice."""
    tip = tip or ""
    from PySide6.QtGui import Qt as _QtGui, QTextDocumentFragment
    if not _QtGui.mightBeRichText(tip):
        return tip
    return QTextDocumentFragment.fromHtml(tip).toPlainText().replace("\xa0", " ").replace("\u2028", "\n")


def breakable(text):
    """``text`` with an invisible break point (a zero-width space) every LONG_RUN letters inside any very long
    word, so a wrapped label wraps a long path or name instead of sticking out of its card."""
    if not text or len(text) <= LONG_RUN:
        return text
    out, run = [], 0
    for char in text:
        if char.isspace() or char == "\u200b":
            run = 0
        else:
            run += 1
            if run > LONG_RUN:
                out.append("\u200b")
                run = 1
        out.append(char)
    return "".join(out)


PAIR = 18   # the last two words stay together while they are this short, or a narrow window gets a word cut off


def paired(text):
    """``text`` with its last two words held together (a no-break space), so a wrapped line never leaves one short
    word alone under it (25 Dec). Only from four words on."""
    head, space, last = text.rpartition(" ")
    if not space or not last or head.count(" ") < 2 or len(last) + len(head.rpartition(" ")[2]) > PAIR:
        return text
    return f"{head}\u00a0{last}"


class Words(QLabel):
    """A label whose words wrap, never to one lone word (paired), and whose very long words wrap too (breakable).
    ``text()`` is the text it was given."""

    def __init__(self, text=""):
        super().__init__()
        self._whole = ""
        self.setWordWrap(True)
        self.setText(text)

    def setText(self, text):
        self._whole = text
        super().setText(breakable(paired(text)) if text else text)

    def text(self):
        return self._whole


def label(text, role="body", wrap=False):
    widget = Words(text) if wrap else QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    return widget


BROKEN_TEXT = "This part couldn’t load."
BROKEN_DETAIL = "The rest of Connect still works. A report helps to fix it."


class BrokenPart(QFrame):
    """What a section shows in place of itself when building it failed (crash_guard.guarded, code X05)."""

    def __init__(self, where=""):
        super().__init__()
        self.setObjectName("brokenPart")
        self.where = where
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(label(BROKEN_TEXT, "row-title", wrap=True))
        words.addWidget(label(BROKEN_DETAIL, "small", wrap=True))
        layout.addLayout(words, 1)
        self.report = button("Report a problem", self.report_problem)
        layout.addWidget(self.report, 0, Qt.AlignmentFlag.AlignVCenter)

    def report_problem(self):
        window = self.window()
        if hasattr(window, "report_problem"):
            window.report_problem()


class OneLine(QLabel):
    """One line of words that never wraps and never asks for more width than it gets: with too little room it
    ends in "…" and the whole text becomes the tooltip. ``text()`` stays the whole text.

    A plain one-line QLabel's minimum width is its whole text. A long line from real data (a server path, a
    summary of what was found) then made a page wider than the window, and the page's centring margins grew
    with it until Qt ran out of stack (the 0.4.9 build9 Settings crash).
    """

    def __init__(self, text="", role="body"):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("role", role)
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)   # wants its text, needs nothing

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def shown_text(self):
        room = self.contentsRect().width()
        return self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, max(0, room))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._tip()

    def setText(self, text):
        super().setText(text)
        self._tip()

    def _tip(self):
        whole = self.text()
        self.setToolTip("" if self.shown_text() == whole else plain_tip(whole))

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.setFont(self.font())
        painter.drawText(self.contentsRect(), int(self.alignment()) | int(Qt.TextFlag.TextSingleLine), self.shown_text())
        painter.end()


from PySide6.QtWidgets import QLayout  # noqa: E402


class SpillRow(QLayout):
    """Words on the left and controls on the right, as one row while the words keep ``room`` px; with less, the
    controls go under the words, left-aligned and wrapping, so neither is ever cut (22 Dec, the finished build:
    "Revision" lost its number beside History's buttons). The first item added is the words (a widget or a
    layout), the rest are the controls. ``room``: px, or a callable giving them when laid out (a top line's own
    width once its font is known). ``tight``: the controls follow right after the words (a name's pills), not at
    the far right."""

    def __init__(self, parent=None, spacing=12, room=160, tight=False):
        super().__init__(parent)
        self.items = []
        self.gap = spacing
        self.room = room
        self.tight = tight
        self.setContentsMargins(0, 0, 0, 0)

    def set_words(self, words):
        """The words: a layout or a widget (the first item)."""
        if isinstance(words, QLayout):
            self.addChildLayout(words)
            self.items.insert(0, words)   # a layout is its own item
        else:
            self.addWidget(words)
        self.invalidate()
        return words

    # QLayout's own ----------------------------------------------------------------------------------------------
    def addItem(self, item):   # noqa: N802
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, index):   # noqa: N802
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index):   # noqa: N802
        return self.items.pop(index) if 0 <= index < len(self.items) else None

    def expandingDirections(self):   # noqa: N802
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self):   # noqa: N802
        return True

    def heightForWidth(self, width):   # noqa: N802
        margins = self.contentsMargins()
        inner = width - margins.left() - margins.right()
        return self._place(QRect(0, 0, inner, 0), move=False) + margins.top() + margins.bottom()

    def minimumSize(self):   # noqa: N802
        margins = self.contentsMargins()
        width = max([self._words_min()] + [item.sizeHint().width() for item in self._controls()] or [0])
        words = self._words()
        height = words.minimumSize().height() if words is not None else 0
        return QSize(width + margins.left() + margins.right(), height + margins.top() + margins.bottom())

    def sizeHint(self):   # noqa: N802
        margins = self.contentsMargins()
        words = self._words()
        width = (max(self._need(), words.sizeHint().width()) if words is not None else 0) + self._side_width()
        width += self.gap if words is not None and self._controls() else 0
        width += margins.left() + margins.right()
        return QSize(width, self.heightForWidth(width))

    def setGeometry(self, rect):   # noqa: N802
        super().setGeometry(rect)
        margins = self.contentsMargins()
        self._place(rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom()), move=True)

    # Arranging ------------------------------------------------------------------------------------------------
    def _words(self):
        return self.items[0] if self.items else None

    def _controls(self):
        return [item for item in self.items[1:] if not (item.widget() is not None and item.widget().isHidden())]

    def _need(self):
        room = self.room() if callable(self.room) else self.room
        return max(int(room or 0), self._words_min())

    def _words_min(self):
        words = self._words()
        return words.minimumSize().width() if words is not None else 0

    def _side_width(self):
        controls = self._controls()
        return sum(item.sizeHint().width() for item in controls) + self.gap * max(0, len(controls) - 1)

    def side_by_side(self, width):
        """True when the controls sit beside the words at ``width`` (inside the margins)."""
        controls = self._controls()
        return not controls or width >= self._need() + self.gap + self._side_width()

    @staticmethod
    def _height(item, width):
        return item.heightForWidth(width) if item.hasHeightForWidth() else item.sizeHint().height()

    def _place(self, rect, move):
        words, controls = self._words(), self._controls()
        width = rect.width()
        if words is None:
            return 0
        if self.side_by_side(width):
            side = self._side_width()
            room = width - side - (self.gap if controls else 0)
            if self.tight:
                room = min(room, max(self._need(), words.sizeHint().width()))
            high = self._height(words, room)
            tallest = max([high] + [item.sizeHint().height() for item in controls])
            if move:
                words.setGeometry(QRect(rect.x(), rect.y() + (tallest - high) // 2, room, high))
                x = rect.x() + room + self.gap
                for item in controls:
                    hint = item.sizeHint()
                    item.setGeometry(QRect(x, rect.y() + (tallest - hint.height()) // 2, hint.width(), hint.height()))
                    x += hint.width() + self.gap
            return tallest
        high = self._height(words, width)
        if move:
            words.setGeometry(QRect(rect.x(), rect.y(), width, high))
        x, y, line = rect.x(), rect.y() + high + self.gap // 2 + 2, 0
        for item in controls:
            hint = item.sizeHint()
            if x > rect.x() and x + hint.width() > rect.x() + width:
                x, y, line = rect.x(), y + line + self.gap // 2 + 2, 0
            if move:
                item.setGeometry(QRect(x, y, min(hint.width(), width), hint.height()))
            x += hint.width() + self.gap // 2 + 2
            line = max(line, hint.height())
        return y + line - rect.y()


ICON_GAP = 4   # with Qt's own 4 px, 8 px between a button's icon and its words (Mossort)
# Icon sizes, Mossort's (build11 feedback: ours were oversized). A button's icon beside its words is 14 px, like
# Mossort's 14 px glyph by 15 px words; an icon-only button's 16 px, like its menu glyphs.
BUTTON_ICON, ICON_ONLY = 14, 16
TILE_MAX = 44     # Mossort's largest row tile (FeatureRows: 44 px, an 18 px glyph)


@ends_painters
def spaced_icon(name, tint, size=16, ratio=2.0):
    """``name`` with room after it, so a button's words start 8 px after the icon, not touching it."""
    image = QPixmap(round((size + ICON_GAP) * ratio), round(size * ratio))
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.drawPixmap(QPointF(0, 0), icon_pixmap(name, tint, size))
    painter.end()
    return QIcon(image)


def button(text, action, kind="secondary", icon_name=None):
    widget = QPushButton(text)
    widget.setProperty("kind", kind)
    if not text and icon_name:
        # An icon alone sits in the middle of a square hover (the owner, 20 and 23 Dec): never at its left edge,
        # never in a sliver as narrow as the icon. A caller that wants another size calls square_icon again.
        square_icon(widget, ICON_BOX)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon_name:
        tint = {"primary": "text", "danger": "error"}.get(kind, "text" if kind == "secondary" else "secondary")
        widget.setIcon(spaced_icon(icon_name, tint, BUTTON_ICON) if text else icon(icon_name, tint, ICON_ONLY))
        widget.setIconSize(QSize(BUTTON_ICON + ICON_GAP, BUTTON_ICON) if text else QSize(ICON_ONLY, ICON_ONLY))
    if action is not None:
        widget.clicked.connect(action)
    return widget


class WrapLink(QPushButton):
    """A link whose words wrap, for words that come from outside (a source's title): a plain link is one line and
    never narrower than its words, so one long title made its whole page wider than the window and the ends of every
    text on that page were cut off."""

    def __init__(self, words, action=None, icon_name=None):
        super().__init__()   # its words are a label's: a button's own never wrap
        self.setProperty("kind", "link")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.setAccessibleName(words)
        row = QHBoxLayout(self)
        row.setContentsMargins(1, 3, 1, 3)
        row.setSpacing(8)
        self.glyph = None
        if icon_name:
            self.glyph = QLabel()
            self.glyph.setPixmap(icon_pixmap(icon_name, "secondary", BUTTON_ICON))
            self.glyph.setFixedSize(BUTTON_ICON, BUTTON_ICON)
            row.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignTop)
        self.words = label(words, "link-words", wrap=True)
        row.addWidget(self.words, 1)
        for part in (self.glyph, self.words):
            if part is not None:   # a press anywhere on it is the button's
                part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        if action is not None:
            self.clicked.connect(action)

    def text(self):
        return self.words.text()

    def wordWrap(self):   # noqa: N802 - as a label
        return True

    def sizeHint(self):   # noqa: N802
        """All its words on one line; it takes less, and more lines, where there is less room."""
        self.words.ensurePolished()
        margins = self.layout().contentsMargins()
        width = margins.left() + margins.right() + self.words.fontMetrics().horizontalAdvance(self.text()) + 2
        if self.glyph is not None:
            width += self.glyph.width() + self.layout().spacing()
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):   # noqa: N802
        self.words.ensurePolished()
        least = self.layout().totalMinimumSize().width()
        hint = self.sizeHint()
        return QSize(min(least, hint.width()), hint.height())

    def light(self, on):
        self.words.setProperty("lit", on)
        repolish(self.words)

    def enterEvent(self, event):   # noqa: N802
        self.light(True)
        super().enterEvent(event)

    def leaveEvent(self, event):   # noqa: N802
        self.light(False)
        super().leaveEvent(event)


def icon_button(icon_name, words, action=None, *, size=32, icon_size=ICON_ONLY, tint="secondary", tip=None):
    """A small square button that shows an icon alone (a toast's or a dialog's close): ``size`` px each way,
    the icon exactly in its middle and its hover the whole square, the same size in every state (23 Dec,
    the owner: the toast's "x" sat at the right edge of its hover). ``words`` name it for a screen reader;
    ``tip`` is its tooltip, when it has one."""
    widget = QPushButton()
    widget.setProperty("kind", "ghost")
    square_icon(widget, size)
    widget.setIcon(icon(icon_name, tint, icon_size))
    widget.setIconSize(QSize(icon_size, icon_size))
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    widget.setAccessibleName(words)
    if tip:
        widget.setToolTip(tip)
    if action is not None:
        widget.clicked.connect(action)
    return widget


ICON_BOX = 36   # an icon-only button's square, unless its place asks for another of ICON_BOXES
# Every size an icon-only button takes (width, height). Each has a style sheet rule (apply_theme): Qt applies
# a rule's least and most sizes over setFixedSize, so the plain button's "min-height: 20px" and padding made
# a 26 px close 38 px tall and pushed its icon out of the middle.
ICON_BOXES = ((26, 26), (30, 30), (32, 32), (34, 34), (36, 32), (36, 36), (42, 42))


def square_icon(widget, width, height=None):
    """Hold an icon-only push button at ``width`` x ``height`` (one of ICON_BOXES) with nothing inside but its
    icon, in the middle: its hover is that whole box, in every state."""
    height = width if height is None else height
    if (width, height) not in ICON_BOXES:
        raise ValueError(f"{width}x{height} is not one of components.ICON_BOXES")
    restyle = widget.property("iconBox") not in (None, f"{width}x{height}")
    widget.setProperty("iconOnly", True)
    widget.setProperty("iconBox", f"{width}x{height}")
    widget.setFixedSize(width, height)
    if restyle:
        repolish(widget)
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


def set_tip(widget, text):
    """A tooltip, set only when it changes (each set sends the widget an event and restyles nothing useful)."""
    if widget.toolTip() != text:
        widget.setToolTip(text)


def repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


@contextlib.contextmanager
def measured_once():
    """While the page is laid out in here, every Column keeps the heights it was asked for (see Column)."""
    Column.inside += 1
    if Column.inside == 1:
        Column.turn += 1
    try:
        yield
    finally:
        Column.inside -= 1


class Column(QVBoxLayout):
    """A column that is measured once at each width while the page around a moving section is laid out.

    Qt remembers one width. A page that is laid out asks for two, the width a card has and the one its words would like,
    so every card was measured down to its last row twice at every level around it: while a group of 60 settings opened,
    that was half of every frame. Only inside measured_once(): a row deep inside that changes tells the card right around
    it and the ones further up only passes later, so a height kept any longer would be an old one."""

    turn = inside = 0

    def __init__(self, parent=None):
        self.known, self.changes, self.known_in = {}, 0, 0   # before Qt's own part, which already calls invalidate()
        if parent is None:
            super().__init__()
        else:
            super().__init__(parent)

    nested = False   # a layout inside it changes without a word (Qt tells it with the next pass): nothing is remembered

    def addLayout(self, *args):   # noqa: N802 - Qt's name
        self.nested = True
        super().addLayout(*args)

    def insertLayout(self, *args):   # noqa: N802
        self.nested = True
        super().insertLayout(*args)

    def invalidate(self):
        self.known.clear()
        self.changes += 1
        super().invalidate()

    def _heights(self, width):
        """(height, least height) at ``width``."""
        if self.known_in != Column.turn:
            self.known_in = Column.turn
            self.known.clear()
        found = self.known.get(width)
        if found is None:
            changes = self.changes
            height = super().heightForWidth(width)
            self.known[width] = (height, height)   # Qt's least height asks for the height first
            found = (height, super().minimumHeightForWidth(width))
            if self.changes == changes and not self.nested:
                self.known[width] = found
            else:   # (or a row got its look, and another height, while it was measured)
                self.known.clear()
        return found

    def heightForWidth(self, width):   # noqa: N802 - Qt's name
        return self._heights(width)[0] if Column.inside else super().heightForWidth(width)

    def minimumHeightForWidth(self, width):   # noqa: N802
        return self._heights(width)[1] if Column.inside else super().minimumHeightForWidth(width)


def card(kind="card", spacing=10, margins=(26, 22, 26, 22)):
    widget = QFrame()
    widget.setObjectName(kind)
    layout = Column(widget)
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


NAV_ICONS = {"Support": "Heart", "Mods": "Puzzle"}
NAV_TAG_COLORS = {"success": "success", "warning": "warning", "error": "error", "neutral": "secondary",
                  "accent": "accentHighlight", "later": "#8C8286"}


BADGE_POP_MS = 220
BADGE_SWAP_MS = 120


def out_back():
    from PySide6.QtCore import QEasingCurve
    return QEasingCurve(QEasingCurve.Type.OutBack)


HOVER_STEPS = 8   # a nav icon's hover tone moves in eighths


class NavButton(QPushButton):
    """A sidebar item in Mossort's proportions: 50 high, a 20 px glyph centred 29 px in, the 16 px name at
    61 px, and an optional tag on the right ("Live", "Later"). The selected item's crimson pill is one widget
    behind all the items (SelectionPill), so it can slide; the item itself only fades in a faint hover.
    Painted by hand; ``text()`` stays the plain name for screen readers and tests."""

    HEIGHT = 50
    # Phosphor draws in a 256 box with room around the glyph: a 19 px box gives the round glyphs (Worlds,
    # Help) 16 px, Mossort's sidebar size (WinUI's 16 px item icon; build11: 20 px looked oversized).
    ICON = 19

    def warm(self):
        """Draw this item's icon in its two resting tones ahead: the page change that selects it doesn't draw an
        SVG inside its first frame (the fade into Worlds took 22.6 ms: Home's and Worlds' icons drawn cold)."""
        from .theme import color, glyph_pixmap
        if self.isEnabled():
            for tone in (QColor("#FFFFFF"), color("muted")):
                glyph_pixmap(self.icon_name, tone, self.ICON)

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "warmed", False):
            self.warmed = True
            QTimer.singleShot(0, self, self.warm)   # after the first paint, not in it

    def __init__(self, name, action=None, tag=None, label=None):
        super().__init__(name)
        self.name = name
        self.label = label or name
        self.icon_name = NAV_ICONS.get(name, name)
        self.compact = False
        self.fold = 0.0   # 0 the full item, 1 the icon only; in between while the sidebar folds (Window.apply_fold)
        self.tag = None
        self.setProperty("kind", "nav")
        self.setCheckable(action is not None)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAccessibleName(self.label)
        self.setFixedHeight(self.HEIGHT)
        from .theme import Tween
        self.hover = Tween(self, 0.0, "press")
        self.hover.changed.connect(self.update)
        self.press = Tween(self, 0.0, "press")
        self.press.changed.connect(self.update)
        self.pressed.connect(lambda: self.press.to(1.0))
        self.released.connect(lambda: self.press.to(0.0))
        self.toggled.connect(lambda _on: self.update())
        if action is not None:
            self.clicked.connect(action)
        self.set_tag(tag)
        # A count on the right (Friends: new requests): crimson, hidden at 0. It pops in over 220 ms (ease out
        # back); a new number fades over the old one in 120 ms.
        self.count = 0
        self.shown_count = 0
        self.old_count = 0
        self.pop = Tween(self, 0.0, BADGE_POP_MS, curve=out_back)
        self.pop.changed.connect(self.update)
        self.swap = Tween(self, 1.0, BADGE_SWAP_MS)
        self.swap.changed.connect(self.update)

    def set_count(self, count):
        """The number on the right of the item; 0 hides it."""
        count = max(0, int(count or 0))
        if count == self.count:
            return
        before, self.count = self.count, count
        if count and not before:
            self.shown_count = count
            self.swap.stop()
            self.swap.value = self.swap.target = 1.0
            self.pop.stop()
            self.pop.value = self.pop.target = 0.0
            self.pop.to(1.0, animate=self.isVisible())
        elif not count:
            self.pop.to(0.0, animate=False)
        else:
            self.old_count, self.shown_count = self.shown_count, count
            self.swap.stop()
            self.swap.value = self.swap.target = 0.0
            self.swap.to(1.0, animate=self.isVisible())
        self.setAccessibleName(f"{self.label}, {count} new" if count else self.label)
        self.update()

    def paint_count(self, painter, rect, right, selected):
        """The count's crimson pill (20 high, radius 10, 12 px bold white); returns its left edge."""
        grow = self.pop.value
        if grow <= 0.001:
            return right
        small = QFont(self.font())
        small.setPixelSize(12)
        small.setWeight(QFont.Weight.Bold)
        metrics = QFontMetricsF(small)
        words = str(self.shown_count) if self.shown_count < 100 else "99+"
        width = max(20.0, metrics.horizontalAdvance(words) + 12)
        box = QRectF(right - width, (rect.height() - 20) / 2, width, 20)
        painter.save()
        painter.translate(box.center())
        painter.scale(grow, grow)
        painter.translate(-box.center())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 56) if selected else QColor(COLORS["accentHighlight"]))
        painter.drawRoundedRect(box, 10, 10)
        painter.setFont(small)
        flags = Qt.AlignmentFlag.AlignCenter
        if self.swap.value < 1.0 and self.old_count:
            painter.setOpacity(1.0 - self.swap.value)
            old = str(self.old_count) if self.old_count < 100 else "99+"
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(box, flags, old)
            painter.setOpacity(self.swap.value)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(box, flags, words)
        painter.restore()
        return box.left()

    def icon_scale(self):
        from .theme import reduces_motion
        if reduces_motion() or not self.isEnabled():
            return 1.0
        return 1.0 + 0.10 * self.hover.value - 0.18 * self.press.value

    def set_tag(self, tag):
        """``(words, tone)`` or None."""
        if tag != self.tag:
            self.tag = tag
            self.update()

    def tag_text(self):
        return self.tag[0] if self.tag else ""

    def set_compact(self, compact):
        self.set_fold(1.0 if compact else 0.0)

    def set_fold(self, fold):
        """Part of the way to icon only: the icon slides to the middle and the name fades out under the edge."""
        fold = min(1.0, max(0.0, float(fold)))
        compact = fold >= 1.0
        if fold != self.fold or compact != self.compact:
            self.fold, self.compact = fold, compact
            self.update()

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.isEnabled():
            self.hover.to(1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.hover.to(0.0)

    def sizeHint(self):
        return QSize(self.HEIGHT if self.compact else 256, self.HEIGHT)

    def minimumSizeHint(self):
        return QSize(self.HEIGHT, self.HEIGHT)

    @ends_painters
    def paintEvent(self, event):
        from .theme import color, glyph_pixmap, mix
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        selected = self.isChecked()
        hover = 0.0 if selected or not self.isEnabled() else self.hover.value
        if hover > 0:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(mix("rgba(255,255,255,0)", "rowHover", hover))
            painter.drawRoundedRect(rect, 10, 10)
        if selected:
            tone, icon_tone = QColor("#FFFFFF"), QColor("#FFFFFF")
        elif self.isEnabled():
            # In eighths: a hover draws at most nine tones of each icon, each once (theme's cache), instead of a
            # new SVG drawing on every frame of the fade.
            tone, icon_tone = color("text"), mix("muted", "text", round(hover * HOVER_STEPS) / HOVER_STEPS)
        else:
            tone = icon_tone = QColor(NAV_TAG_COLORS["later"])
        size = self.ICON
        centre = 29 + (rect.width() / 2 - 29) * self.fold if self.fold < 1.0 else rect.width() / 2
        pixmap = glyph_pixmap(self.icon_name, icon_tone, size)
        if pixmap is None and self.icon_name:
            pixmap = _render_svg(_icon_svg(NAV_ICONS.get(self.name, self.name) if self.name in ICON_PATHS
                                           else "Heart", icon_tone.name()), size)
        grow = self.icon_scale()
        if abs(grow - 1.0) > 1e-3:   # the icon grows 1.10 under the pointer and dips to 0.92 when pressed
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            middle = QPointF(centre, rect.height() / 2)
            painter.translate(middle)
            painter.scale(grow, grow)
            painter.translate(-middle)
        # the 19 px icon in the 50 px item: half a pixel up, not down (the heart's own shape sits low in its
        # box, and with the half pixel it was 1.5 px under the middle of the folded item's hover; 23 Dec)
        if pixmap is not None:
            painter.drawPixmap(QPointF(round(centre - size / 2), int((rect.height() - size) / 2)), pixmap)
        if abs(grow - 1.0) > 1e-3:
            painter.restore()
        if self.compact:
            if self.pop.value > 0.001:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(COLORS["accentHighlight"]))
                painter.drawEllipse(QPointF(rect.width() - 9, 11), 4 * self.pop.value, 4 * self.pop.value)
                return
            if self.tag and self.tag[1] != "later":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(COLORS.get(NAV_TAG_COLORS.get(self.tag[1], "secondary"), "#BDB2B5")))
                painter.drawEllipse(QPointF(rect.width() - 9, 11), 3.5, 3.5)
            return
        font = QFont(self.font())
        font.setPixelSize(16)
        font.setWeight(QFont.Weight.Medium)   # the same weight selected or not: the name never changes width
        if self.fold > 0.0:
            # Folding: the whole name, cut by the narrowing edge rather than re-elided each frame, fading out
            # over the first 60 % of the way; no tag or count until it rests.
            painter.setOpacity(max(0.0, 1.0 - self.fold / 0.6))
            painter.setFont(font)
            painter.setPen(tone)
            painter.drawText(QRectF(61 - (29 - centre), 0, 256, rect.height()),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.label)
            return
        right = rect.width() - 12
        if self.pop.value > 0.001:
            right = self.paint_count(painter, rect, right, selected) - 8
        if self.tag:
            right = self.paint_tag(painter, rect, right, selected) - 8
        painter.setFont(font)
        painter.setPen(tone)
        text_rect = QRectF(61, 0, max(0.0, right - 61), rect.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         QFontMetricsF(font).elidedText(self.label, Qt.TextElideMode.ElideRight, text_rect.width()))

    def paint_tag(self, painter, rect, right, selected):
        """Mossort's tag: radius 10, 8 x 2 inside, Accent soft with the crimson hairline, 12 SemiBold."""
        from .theme import color
        words, kind = self.tag
        small = QFont(self.font())
        small.setPixelSize(12)
        small.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetricsF(small)
        later = kind == "later"
        dot = 0 if later or kind == "accent" else 10
        width = metrics.horizontalAdvance(words) + 16 + dot
        box = QRectF(right - width, (rect.height() - 20) / 2, width, 20)
        tone = QColor("#FFFFFF") if selected else (QColor(NAV_TAG_COLORS["later"]) if later else color("accentText"))
        painter.setPen(QPen(QColor(255, 255, 255, 60) if selected else (
            QColor(255, 255, 255, 26) if later else color("glassBorder")), 1))
        painter.setBrush(QColor(255, 255, 255, 36) if selected else (
            QColor(255, 255, 255, 10) if later else color("accentSoft")))
        painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        if dot:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#FFFFFF") if selected else
                             QColor(COLORS.get(NAV_TAG_COLORS.get(kind, "secondary"), "#BDB2B5")))
            painter.drawEllipse(QPointF(box.left() + 11, box.center().y()), 3, 3)
        painter.setFont(small)
        painter.setPen(tone)
        painter.drawText(box.adjusted(8 + dot, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         words)
        return box.left()


class SelectionPill(QWidget):
    """The sidebar's selected-item pill (Mossort's gliding sidebar): one filled accentDark shape behind the
    items that slides to the selected one in 300 ms, from wherever it is (a second click mid-way turns it
    there). Follows its item when the sidebar's layout moves it (Hosting appearing above, say)."""

    def __init__(self, parent):
        super().__init__(parent)
        from .theme import Tween
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.item = None
        self.start = QRectF()
        self.end = QRectF()
        self.tween = Tween(self, 1.0, "pill")
        self.tween.changed.connect(self._step)
        self.hide()
        parent.installEventFilter(self)

    @property
    def running(self):
        return self.tween.running

    def target_rect(self):
        if self.item is None or self.item.isHidden():
            return QRectF()
        return QRectF(self.item.geometry())

    def select(self, item, animate=True):
        if item is self.item and (self.running or self.geometry() == self.target_rect().toRect()):
            return
        self.item = item
        target = self.target_rect()
        if target.isEmpty():
            self.tween.stop()
            self.hide()
            return
        if self.isHidden() or not animate or not self.parentWidget().isVisible():
            self.tween.stop()
            self.tween.value = self.tween.target = 1.0
            self.start = self.end = target
            self.setGeometry(target.toRect())
            self.show()
            self.lower()
            return
        self.start = QRectF(self.geometry())
        self.end = target
        self.tween.stop()
        self.tween.value = 0.0
        self.tween.target = 0.0
        self.tween.to(1.0)

    def _step(self, t):
        rect = QRectF(self.start.x() + (self.end.x() - self.start.x()) * t,
                      self.start.y() + (self.end.y() - self.start.y()) * t,
                      self.start.width() + (self.end.width() - self.start.width()) * t,
                      self.start.height() + (self.end.height() - self.start.height()) * t)
        self.setGeometry(rect.toAlignedRect() if t >= 1 else QRect(round(rect.x()), round(rect.y()),
                                                                     round(rect.width()), round(rect.height())))

    def follow(self):
        """The item moved or resized (the sidebar's layout changed): stay on it, or keep heading for it."""
        target = self.target_rect()
        if target.isEmpty():
            self.hide()
            return
        if self.running:
            self.end = target
        elif QRectF(self.geometry()) != target:
            self.start = self.end = target
            self.setGeometry(target.toRect())
            self.show()
            self.lower()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize):
            QTimer.singleShot(0, self, self.follow)
        return False

    @ends_painters
    def paintEvent(self, event):
        from .theme import color
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color("accentDark"))
        painter.drawRoundedRect(QRectF(self.rect()), 10, 10)


class SearchButton(SoftButton):
    """The top bar's "Search" (Mossort): a glass button, 12 x 8 inside, a 14 px magnifier and 15 px words; a
    click opens the search. Ctrl+K still opens it, but no key label shows (the owner: no keyboard-navigation
    visuals). Narrow windows show only the magnifier."""

    def __init__(self, words, keys, action):
        super().__init__("Search", "ghost", "Search", 14)
        self.words, self.keys = words, keys
        self.compact = False
        self.role = "search"
        self.pad = (12, 8)
        self.setObjectName("search")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(words)
        self.setToolTip(words)
        self.clicked.connect(action)

    def set_compact(self, compact):
        if compact != self.compact:
            self.compact = compact
            self.setText("" if compact else "Search")
            self.icon_size = 18 if compact else 14
            self.updateGeometry()
            self.update()


class IconButton(SoftButton):
    """A top bar icon button (Mossort): an 18 px glyph, 12 x 8 inside, no fill until hovered. ``badge`` draws a
    small crimson dot on it (the bell while there are notifications not yet looked at)."""

    def __init__(self, glyph_name, words, action=None):
        super().__init__("", "ghost", glyph_name, 18)
        self.pad = (12, 8)
        self.badge = False
        self.setAccessibleName(words)
        self.setToolTip(words)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        if action is not None:
            self.clicked.connect(action)

    def colours(self):
        """More discreet than a menu row (build13 feedback): a 4 % tint under the pointer, 2 % pressed."""
        from .theme import color
        return (color("rgba(255,255,255,0)"), color("rgba(255,255,255,0.04)"), color("rgba(255,255,255,0.02)"),
                None, None, None)

    def set_badge(self, on):
        if on != self.badge:
            self.badge = on
            self.update()

    @ends_painters
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.badge:
            from .theme import color
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(color("canvas"), 1.5))
            painter.setBrush(color("accent"))
            centre = QPointF(self.width() / 2 + 6.5, self.height() / 2 - 6.5)
            painter.drawEllipse(centre, 4, 4)


class Avatar(QWidget):
    """Mossort's avatar: a 40 px circle with the name's first letter, and an 11 px status dot."""

    def __init__(self, size=40):
        super().__init__()
        self.letter = ""
        self.tone = "neutral"
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_person(self, name, tone):
        letter = (name or "?").strip()[:1].upper()
        if (letter, tone) != (self.letter, self.tone):
            self.letter, self.tone = letter, tone
            self.update()

    @ends_painters
    def paintEvent(self, event):
        from .theme import color
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        painter.setPen(QPen(color("glassBorder"), 1))
        painter.setBrush(color("accentSoft"))
        painter.drawEllipse(rect.adjusted(0.5, 0.5, -0.5, -0.5))
        face = QFont(self.font())
        face.setPixelSize(16)
        face.setWeight(QFont.Weight.DemiBold)
        painter.setFont(face)
        painter.setPen(color("text"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.letter)
        dot = 11
        box = QRectF(rect.right() - dot, rect.bottom() - dot, dot, dot)
        painter.setPen(QPen(color("canvas"), 2))
        painter.setBrush(QColor(TONES.get(self.tone, COLORS["secondary"])))
        painter.drawEllipse(box.adjusted(1, 1, -1, -1))


# Own art for each map (no game artwork): sky top, sky bottom, three hill colours and a sun.
MAP_ART = {
    "The Island": ("#0E2A33", "#2E6B6A", ("#1D4B45", "#14362F", "#0B201C"), "#F4D58D"),
    "The Center": ("#13242A", "#3F6E64", ("#2A5246", "#1B3A30", "#0E221B"), "#F7E3A1"),
    "Ragnarok": ("#1B1530", "#5A3D63", ("#3C2C4F", "#2A1F3A", "#171126"), "#FFB38A"),
    "Scorched Earth": ("#3A1E10", "#B86B2E", ("#7A4320", "#5A2F16", "#33190B"), "#FFE0A3"),
    "Aberration": ("#120A24", "#3B1F6B", ("#2C1752", "#1E0F3A", "#100823"), "#9FF0FF"),
    "Extinction": ("#201014", "#6B2A2E", ("#4A1E22", "#321417", "#1C0B0D"), "#FF8A7A"),
    "Valguero": ("#10202E", "#3E6E8E", ("#29506A", "#1B394D", "#0F2130"), "#FFF1C2"),
    "Genesis: Part 1": ("#0D1F2A", "#2D5E7A", ("#1F4760", "#153347", "#0B1E2B"), "#C7F0FF"),
    "Genesis: Part 2": ("#0B1022", "#2A3570", ("#1E2856", "#141C3E", "#0A0F24"), "#B9C8FF"),
    "Crystal Isles": ("#1A1030", "#5B3C8C", ("#3F2A69", "#2B1D4B", "#170F2B"), "#FFD3F5"),
    "Lost Island": ("#0F2626", "#3A7A6C", ("#24574C", "#183F37", "#0C2420"), "#FFE6A8"),
    "Fjordur": ("#0E1A2A", "#4A6E8A", ("#2E4C62", "#203748", "#111F2A"), "#E6F4FF"),
}
UNKNOWN_ART = (("#13202A", "#3A5468", ("#26394A", "#1A2836", "#0E1720"), "#F0E2B6"),
               ("#1E1420", "#5A3A55", ("#3E2840", "#2B1C2E", "#170F19"), "#FFC9A8"),
               ("#1A1A12", "#6A6034", ("#4A4424", "#342F19", "#1C190D"), "#FFF0B0"))


def picture_fill(rect):
    """The warm ground behind every picture (round 2 review): a glow from the top-left corner that cools to
    near black. Pictures are cached, so it is drawn once per size."""
    from math import hypot
    fill = QRadialGradient(rect.topLeft(), max(1.0, hypot(rect.width(), rect.height())))
    fill.setColorAt(0, QColor("#3A1014"))
    fill.setColorAt(0.55, QColor("#190A0B"))
    fill.setColorAt(1, QColor("#0D0909"))
    return fill


class Emblem(QWidget):
    """A world's picture: until sharever.app stores one, every world wears the rex emblem on a dark tile
    (Mossort step 4). Above 44 px the detailed drawing, at 44 px and below the simple one."""

    SMALL = 44
    _renderers = {}

    def __init__(self, name="", radius=12, parent=None, emblem="rex"):
        super().__init__(parent)
        self.radius = radius
        self.emblem = emblem
        self.band = False   # a card's picture band: round only at the top, and a little emblem in a wide strip
        self.art_size = None   # the emblem's own size in px; None: 62/84 of the tile's short side
        self.world = None      # the world whose chosen picture this shows (show_world), or None
        self.site = None
        self._old = None       # the picture fading out while a new one fades in
        self._mix = 1.0
        self._fade = None
        self.map_name = ""     # the world's map: a band shows its picture (round 3 map art)
        self.set_map(name)

    # World pictures (round 2, step 9) ---------------------------------------------------------------
    pictures = None             # the window's world_pictures.WorldPictures
    _watched = None             # every Emblem showing a world's picture (a WeakSet)

    def show_world(self, key, site=None):
        """Wear world ``key``'s chosen picture, and follow it when it changes."""
        import weakref
        from .world_pictures import DEFAULT, picture_key
        self.world, self.site = picture_key(key), site
        if Emblem._watched is None:
            Emblem._watched = weakref.WeakSet()
        Emblem._watched.add(self)
        pictures = Emblem.pictures
        self.set_emblem(pictures.get(self.world, site) if pictures is not None and self.world else DEFAULT,
                        animate=False)

    @classmethod
    def world_changed(cls, key):
        for emblem in list(cls._watched or ()):
            try:
                if emblem.world == key and cls.pictures is not None:
                    emblem.set_emblem(cls.pictures.get(key, emblem.site), animate=emblem.isVisible())
            except RuntimeError:   # its widget is gone
                pass

    def set_emblem(self, name, animate=True):
        """Show emblem ``name``; a change fades across (the normal fade) unless motion is reduced."""
        if name == self.emblem:
            return
        if animate and not reduces_motion() and self.width() > 0:
            self._old = self.grab()
            if self._fade is None:
                self._fade = ClockAnimation(self)
                self._fade.setDuration(MOTION["accordion"])
                self._fade.setEasingCurve(ease())
                self._fade.valueChanged.connect(self._faded)
                self._fade.finished.connect(self._fade_done)
            self._fade.stop()
            self._fade.setStartValue(0.0)
            self._fade.setEndValue(1.0)
            self._mix = 0.0
            self.emblem = name
            self._fade.start()
        else:
            self.emblem = name
            self._old = None
            self._mix = 1.0
        self.update()

    def _faded(self, value):
        self._mix = float(value)
        self.update()

    def _fade_done(self):
        self._old, self._mix = None, 1.0
        self.update()

    def set_map(self, name):
        name = str(name or "")
        self.map_name = name
        self.setToolTip(plain_tip(name))
        self.setAccessibleName(f"Map: {name}" if name else "World picture")
        self.update()

    # Map art in a card's band (round 3): decoded off the UI thread, then faded in over the flat colour.
    BAND_EMBLEM = 44
    band_alone = False   # a picture of its own (a world's header), not the top of a card: round at its foot too

    def band_request(self):
        from .map_art import card_key
        return ("card", card_key(self.map_name), self.width(), self.height(), round(self.devicePixelRatioF(), 3))

    def hasHeightForWidth(self):   # noqa: N802
        return self.band and getattr(self, "band_follows_width", False)

    def heightForWidth(self, width):   # noqa: N802
        """A card's band is the map's whole picture at its own shape: its height follows its width, through
        the layouts' own height-for-width (setting a fixed height from resizeEvent left the card's grid with
        the old height: a wider window put the taller picture under the card's words, build13 sidebar fold)."""
        if not self.hasHeightForWidth():
            return super().heightForWidth(width)
        from .map_art import card_height
        return card_height(width)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.hasHeightForWidth():
            # The box it sits in takes heights from minimums, the grid above from heightForWidth: both agree.
            from .map_art import card_height
            height = card_height(self.width())
            if self.minimumHeight() != height:
                self.setMinimumHeight(height)
        if self.band and self.width() > 0 and self.height() > 0:
            self.band_art()   # asked for at its size, before it is scrolled to: nothing decodes while scrolling

    def band_art(self):
        """The band's map picture if it is decoded, else None (it is asked for, and arrives on ready)."""
        if not self.band or self.width() <= 0 or self.height() <= 0:
            return None
        from . import map_art
        store = map_art.store()
        if not getattr(self, "_art_watch", False):
            self._art_watch = True
            self._art_held = map_art.Held()
            store.ready.connect(self._art_ready)
        return self._art_held.get(*self.band_request())

    def _art_ready(self, request_key):
        try:
            if not self.band or request_key != self.band_request() or self._art_held.request_key == request_key:
                return   # another card's, or on screen already (made again for another card)
        except RuntimeError:   # its widget is gone
            return
        from .frame_clock import clock
        # Only on a still page: a picture of the card taken while something moves (a page change, a fold) held
        # that motion's frame (all-PC pass, 20 Dec); then the picture simply shows with the next frame.
        if self.isVisible() and not reduces_motion() and not clock().running:
            from .map_art import FADE_MS
            self._old = self.grab()
            if getattr(self, "_art_fade", None) is None:
                self._art_fade = ClockAnimation(self)
                self._art_fade.setStartValue(0.0)
                self._art_fade.setEndValue(1.0)
                self._art_fade.valueChanged.connect(self._faded)
                self._art_fade.finished.connect(self._fade_done)
            self._art_fade.setDuration(FADE_MS)
            self._art_fade.stop()
            self._mix = 0.0
            self._art_fade.start()
        self.update()

    @classmethod
    def renderer(cls, emblem, small):
        key = (emblem, small)
        if key not in cls._renderers:
            path = ASSETS / "emblems" / f"emblem-{emblem}{'-small' if small else ''}.svg"
            cls._renderers[key] = QSvgRenderer(str(path))
        return cls._renderers[key]

    _pictures = {}   # (emblem, width, height, ratio, radius, band) -> QPixmap: drawn once, then copied

    @ends_painters
    def paintEvent(self, event):
        ratio = self.devicePixelRatioF()
        art = self.band_art() if self.band else None
        key = (self.emblem, self.width(), self.height(), ratio, self.radius, self.band, self.art_size,
               self.band_request()[1] if art is not None else None)
        picture = self._pictures.get(key)
        if picture is None:
            while len(self._pictures) >= 64:   # the oldest only: a full clear redrew every picture mid-scroll
                del self._pictures[next(iter(self._pictures))]
            picture = QPixmap(self.size() * ratio)
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            painter = QPainter(picture)
            if art is not None:
                self.draw_band(painter, art)
            else:
                self.draw(painter)
            painter.end()
            self._pictures[key] = picture
        from .theme import blit
        painter = QPainter(self)
        if self._old is not None and self._mix < 1.0:
            painter.drawPixmap(0, 0, self._old)
            painter.setOpacity(self._mix)
        blit(painter, picture)

    def band_shape(self, rect):
        shape = QPainterPath()
        shape.addRoundedRect(rect, self.radius, self.radius)
        if self.band_alone:
            return shape
        square = QPainterPath()
        square.addRect(QRectF(rect.left(), rect.center().y(), rect.width(), rect.height() / 2))
        return shape.united(square)

    def draw_band(self, painter, art):
        """A card's band with its map picture: "cover", the cards' shade at its foot, and the world's chosen
        emblem as a 44 px tile at left 14, bottom 12."""
        from .map_art import bottom_shade
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(self.rect())
        painter.save()
        painter.setClipPath(self.band_shape(rect))
        painter.drawImage(rect, art)
        bottom_shade(painter, rect)
        painter.restore()
        painter.setPen(QPen(QColor(255, 255, 255, 23), 1))   # the card's border colour, under the picture
        if self.band_alone:
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), self.radius, self.radius)
        else:
            painter.drawLine(QPointF(0, rect.height() - 0.5), QPointF(rect.width(), rect.height() - 0.5))
        side = self.BAND_EMBLEM
        tile = QRectF(14, rect.height() - 12 - side, side, side)
        shape = QPainterPath()
        shape.addRoundedRect(tile, 12, 12)
        painter.fillPath(shape, picture_fill(tile))
        painter.setPen(QPen(QColor(255, 255, 255, 23), 1))
        painter.drawPath(shape)
        art_side = side * 62 / 84
        box = QRectF(tile.center().x() - art_side / 2, tile.center().y() - art_side / 2, art_side, art_side)
        painter.save()
        painter.setClipPath(shape)
        self.renderer(self.emblem, True).render(painter, box)
        painter.restore()

    def draw(self, painter):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.band:
            from . import map_art
            request = self.band_request()
            if request not in map_art.store().missing:   # the map picture is on its way: the flat colour
                painter.fillPath(self.band_shape(rect), QColor(map_art.PLACEHOLDER))
                return
        shape = QPainterPath()
        shape.addRoundedRect(rect, self.radius, self.radius)
        if self.band:
            square = QPainterPath()
            square.addRect(QRectF(rect.left(), rect.center().y(), rect.width(), rect.height() / 2))
            shape = shape.united(square)
        painter.fillPath(shape, picture_fill(rect))
        if not self.band:   # a band's card draws the border
            painter.setPen(QPen(QColor(255, 255, 255, 23), 1))
            painter.drawPath(shape)
        side = min(rect.width(), rect.height())
        art = self.art_size or side * 62 / 84
        box = QRectF(rect.center().x() - art / 2, rect.center().y() - art / 2, art, art)
        painter.setClipPath(shape)
        if self.emblem.startswith("icon:"):   # an icon instead of a dinosaur (Help's guides: game-general)
            from .theme import filled_pixmap
            glyph = art * 0.6
            pixmap = filled_pixmap(self.emblem[5:], "#FF5A5F", glyph, max(2.0, painter.device().devicePixelRatioF()))
            if pixmap is not None:
                painter.drawPixmap(QPointF(rect.center().x() - glyph / 2, rect.center().y() - glyph / 2), pixmap)
            return
        self.renderer(self.emblem, side <= self.SMALL).render(painter, box)


class MapArt(QWidget):
    """A map's own small picture: layered hills under a sky, drawn here (no game artwork). The same map always
    looks the same; an unknown map gets one of a few calm skies picked by its name."""

    def __init__(self, name, radius=12, parent=None):
        super().__init__(parent)
        self.radius = radius
        self.set_map(name)

    def set_map(self, name):
        name = str(name or "")
        seed = sum(map(ord, name))
        self.art = MAP_ART.get(name) or UNKNOWN_ART[seed % len(UNKNOWN_ART)]
        self.seed = seed
        self.setToolTip(plain_tip(name))
        self.setAccessibleName(f"Map: {name}" if name else "Map")
        self.update()

    _pictures = {}

    @ends_painters
    def paintEvent(self, event):
        ratio = self.devicePixelRatioF()
        key = (self.art, self.seed, self.width(), self.height(), ratio, self.radius)
        picture = self._pictures.get(key)
        if picture is None:
            while len(self._pictures) >= 64:   # the oldest only: a full clear redrew every picture mid-scroll
                del self._pictures[next(iter(self._pictures))]
            picture = QPixmap(self.size() * ratio)
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            painter = QPainter(picture)
            self.draw(painter)
            painter.end()
            self._pictures[key] = picture
        from .theme import blit
        blit(QPainter(self), picture)

    def draw(self, painter):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(rect, self.radius, self.radius)
        painter.setClipPath(clip)
        top, bottom, hills, sun = self.art
        sky = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        sky.setColorAt(0, QColor(top))
        sky.setColorAt(1, QColor(bottom))
        painter.fillRect(rect, sky)
        chance = random.Random(self.seed)
        cx = rect.left() + rect.width() * chance.uniform(0.55, 0.8)
        cy = rect.top() + rect.height() * chance.uniform(0.22, 0.38)
        size = min(rect.width(), rect.height()) * 0.16
        glow = QRadialGradient(QPointF(cx, cy), size * 3.2)
        light = QColor(sun)
        light.setAlpha(90)
        glow.setColorAt(0, light)
        light.setAlpha(0)
        glow.setColorAt(1, light)
        painter.fillRect(rect, glow)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(sun))
        painter.drawEllipse(QPointF(cx, cy), size * 0.55, size * 0.55)
        for layer, colour in enumerate(hills):
            base = rect.top() + rect.height() * (0.52 + layer * 0.15)
            height = rect.height() * (0.13 - layer * 0.025)
            first, second, phase = chance.uniform(1.2, 2.4), chance.uniform(3.5, 6.0), chance.uniform(0, 6.28)
            path = QPainterPath(QPointF(rect.left(), rect.bottom()))
            for step in range(41):
                x = rect.left() + rect.width() * step / 40
                turn = step / 40 * math.pi
                path.lineTo(x, base - height * (0.6 * math.sin(turn * first + phase)
                                                + 0.4 * math.sin(turn * second + phase * 1.7)))
            path.lineTo(rect.right(), rect.bottom())
            path.closeSubpath()
            painter.setBrush(QColor(colour))
            painter.drawPath(path)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(255, 255, 255, 22), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), self.radius, self.radius)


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

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(TONES[self.tone]))
        painter.drawEllipse(self.rect())


class RoundTag(QFrame):
    """A small tag with fully round ends, tinted by its "tone" property ("card" and "big" as the theme had them).
    Painted here, because a style sheet's radius is dropped as soon as it is more than half the tag's height, and that
    height follows the screen's scale and font: on Windows at 150 % every tag had square corners (25 Dec)."""

    LOOK = {"success": ("#24513A", "#0D1A12"), "warning": ("#5A4614", "#1A150A"), "error": ("#5C2A2A", "#1C0F10")}

    def __init__(self):
        super().__init__()
        self.setObjectName("pill")

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPainter, QPen
        from .theme import color
        edge, fill = self.LOOK.get(self.property("tone"), (COLORS["border"], None))
        if str(self.property("big")).lower() == "true":
            edge, fill = "rgba(255,255,255,0.09)", None
        elif str(self.property("card")).lower() == "true" and self.property("tone") == "neutral":
            edge, fill = "rgba(255,255,255,0.16)", "rgba(14,10,11,0.8)"   # it stands on a picture
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color(edge), 1))
        painter.setBrush(color(fill) if fill else Qt.BrushStyle.NoBrush)
        area = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.drawRoundedRect(area, area.height() / 2, area.height() / 2)


class Pill(RoundTag):
    """Status pill: dot plus a short word, tinted by tone."""

    def __init__(self, text="", tone="neutral"):
        super().__init__()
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
        # A refresh that changes nothing changes nothing here either: restyling costs a millisecond or two a
        # pill, and pages refresh while things move (21 Dec, the frame watchdog).
        if getattr(self, "_shown", None) == (text, tone):
            return
        self._shown = (text, tone)
        self.text.setText(text)
        self.dot.set_tone(tone)
        self.setProperty("tone", tone)
        self.text.setProperty("tone", tone)
        repolish(self)
        repolish(self.text)
        self.setAccessibleName(f"Status: {text}")

    def one_line(self):
        """The words end in "…" (whole in the tooltip) where the pill gets less room than they want: a world card's."""
        old, self.text = self.text, OneLine(self.text.text(), "pill")
        self.text.setProperty("tone", old.property("tone"))
        self.layout().replaceWidget(old, self.text)
        old.hide()
        old.deleteLater()


class Meter(QWidget):
    """Thin horizontal bar for resource use. Value in 0..1, or None when unknown.

    Above ``warn_above`` the fill turns to the warning tone; None keeps it plain (progress, not load)."""

    def __init__(self, warn_above=0.85, tone="secondary"):
        super().__init__()
        self.value = None
        self.warn_above = warn_above
        self.tone = tone   # the fill: "secondary" for load, "accent" for a checklist's progress
        self.setFixedHeight(5)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, value):
        self.value = None if value is None else max(0.0, min(1.0, value))
        self.update()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        rect = QRectF(self.rect())
        painter.setBrush(QColor(COLORS["hover"]))
        painter.drawRoundedRect(rect, 2.5, 2.5)
        if self.value:
            warn = self.warn_above is not None and self.value > self.warn_above
            fill = COLORS["warning"] if warn else COLORS[self.tone]
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(QRectF(0, 0, rect.width() * self.value, rect.height()), 2.5, 2.5)


def motion_ms(name):
    """The ``name`` duration from the motion tokens, or 0 when the player or Windows asked for less animation:
    new animations ask here, so reduced motion holds everywhere without a check of their own."""
    return 0 if reduces_motion() else MOTION[name]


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
# 220 ms with a soft start (redesign phase 9): at 150 ms with a fast-out curve the first frame already moved
# about 30 % of the way, and on a 150 % display a frame or two the window took to paint made that read as a
# jump. A gentle start and a little more time spread the same distance over frames you can follow.
MOTION_SEASON = TOKENS["season"]["motion"]
OPEN_MS = TOKENS["season"]["motion"]["accordionOpen"]     # Mossort's sections: 300 ms open
# the owner (build12): opening felt right everywhere, closing a little sudden. A close is now the open played
# backwards: the same 300 ms on the same curve (the tokens' 260 ms close is no longer used).
CLOSE_MS = OPEN_MS
UNLIMITED = 16_777_215  # QWIDGETSIZE_MAX


def ease():
    """The one curve every section uses both ways: ease-in-out, cubic-bezier(0.42, 0, 0.58, 1)."""
    from .theme import in_out_ease
    return in_out_ease()


SURFACES = {"card": "#171415", "hero": "#171415", "worldCard": "#171415", "topic": "#171415", "glass": "#171415",
            "runningBar": "#171415", "step": "#1F1A1B",
            "notice": "#1A150A"}


def surface_colour(widget):
    """The opaque colour a section sits on (its card), or None when it sits on the window's gradient."""
    parent = widget.parentWidget()
    while parent is not None and not parent.isWindow():
        if parent.objectName() in SURFACES:
            return QColor(SURFACES[parent.objectName()])
        if parent.objectName() == "qt_scrollarea_viewport":
            return None
        parent = parent.parentWidget()
    return None


def blit_part(painter, picture, area, ratio):
    """``area`` (logical, in ``picture``'s widget) of a device-pixel ``picture``, drawn 1:1 at the painter's
    origin: the painter is in logical pixels at ``ratio``."""
    painter.save()
    painter.scale(1 / ratio, 1 / ratio)
    painter.drawPixmap(QPoint(0, 0), picture, QRect(round(area.x() * ratio), round(area.y() * ratio),
                                                   round(area.width() * ratio), round(area.height() * ratio)))
    painter.restore()


def plain_canvas(page):
    """``page`` fills itself with the plain canvas (#09090B), the same colour the Backdrop paints under the page
    stack, so Qt may scroll it by moving its pixels (opaque) and nothing shows a seam."""
    from .theme import color
    palette = page.palette()
    palette.setColor(QPalette.ColorRole.Window, color("canvas"))
    page.setPalette(palette)
    page.setAutoFillBackground(True)   # an opaque fill: Qt then moves the pixels to scroll (no OpaquePaintEvent,
    return page                        # which would skip the fill itself)


def backdrop_of(widget):
    """The window's Backdrop behind ``widget``, or None."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, Backdrop):
            return parent
        parent = parent.parentWidget()
    return None


class FadeCover(QWidget):
    """Lies over a folding section and lays what is behind it on top, from fully covered (closed) to clear
    (open): the section fades in as it opens and out as it closes. Behind a section on a card that is the
    card's own colour (a flat fill); behind a card sliding in on a page it is the window's background picture
    (``backdrop``), drawn 1:1. Over the section only, so it costs little; no opacity effect (those rendered off
    screen and left ghosts)."""

    def __init__(self, widget, colour=None, backdrop=None):
        super().__init__(widget.parentWidget())
        self.widget = widget
        self.colour = QColor(colour) if colour is not None else None
        self.backdrop = backdrop
        self.level = 1.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.follow()
        self.show()
        self.raise_()

    def follow(self):
        if self.widget.isHidden():
            self.hide()
            return
        if self.geometry() != self.widget.geometry():
            self.setGeometry(self.widget.geometry())
        if self.isHidden():
            self.show()
            self.raise_()

    def set_level(self, level):
        level = max(0.0, min(1.0, level))
        if level != self.level:
            self.level = level
            self.update()

    @ends_painters
    def paintEvent(self, event):
        if self.level <= 0.0:
            return
        painter = QPainter(self)
        if self.colour is not None:
            colour = QColor(self.colour)
            colour.setAlphaF(self.level)
            painter.fillRect(event.rect(), colour)
            return
        backdrop = self.backdrop
        picture = getattr(backdrop, "cache", None)
        if picture is None or picture.isNull():
            return
        ratio = picture.devicePixelRatio()
        at = self.mapTo(backdrop, QPoint(0, 0))
        painter.setOpacity(self.level)
        painter.scale(1 / ratio, 1 / ratio)
        picture.setDevicePixelRatio(1.0)
        try:
            painter.drawPixmap(QPointF(0, 0), picture, QRectF(round(at.x() * ratio), round(at.y() * ratio),
                                                             round(self.width() * ratio),
                                                             round(self.height() * ratio)))
        finally:
            picture.setDevicePixelRatio(ratio)


class Reveal(QObject):
    """Opens and closes one widget by animating its maximum height between nothing and its full height.

    Every expanding section in Connect goes through here, so they all move alike: 300 ms open and close,
    ease-in-out both ways. Each widget has its own Reveal and each run its own animation, so one section never
    moves another. Every section also fades with the height (FadeCover lays what is behind it over it);
    there is no opacity effect, which rendered off screen and left stale frames ("ghosts").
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
        self.animation = ClockAnimation(self)   # replaced by a fresh one for every run
        self._held = None                          # (width, height) the content is laid out at while moving
        self._run_full = None                      # the full height the current run is heading for
        self._spacer = None                        # stands in for the layout's gap while the widget is folded
                                                   # below it (see _apply)
        self._gap = 0
        self._cover = None                         # FadeCover while it moves
        self._fixed = None                         # the widget's own fixed height (a text box), kept across a run
        self._unfixed = False                      # ... while its minimum is lifted so it can fold
        self._place = None                         # (page width, its own, where it starts) when last drawn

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
        if self._fixed is not None:
            return self._fixed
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
        self._note_fixed()
        if not animate or not self._on_screen(open_) or reduces_motion():
            self._land(open_)
            return False
        if self._fixed is not None and not self._unfixed:
            self._unfixed = True
            self.widget.setMinimumHeight(0)   # a fixed height is a minimum too: it would hold the widget open
        if open_ and self.floor is None and self.widget.isHidden():
            self.value = 0.0
            self._gap = 0   # shown at once (whoever asks sees it open), growing from nothing
            self._apply(0.0)
            self.widget.show()
        self._hold()
        self._run(open_)
        return True

    def _note_fixed(self):
        """A widget with a fixed height (a box of lines, 180 px) folds like any other: its minimum is lifted for
        the run and the fixed height comes back when it lands. Before, the minimum held it at full height, so it
        appeared and went in one frame, and everything below jumped."""
        if self._unfixed or self.floor is not None or self.value not in (0.0, 1.0):
            return   # only at rest: half-way, a maximum that has come down to the minimum is not a fixed height
        low, high = self.widget.minimumHeight(), self.widget.maximumHeight()
        self._fixed = low if low == high and 0 < low < UNLIMITED else None

    def _run(self, open_):
        self._run_full = self.full_height()
        if self._cover is None and self.floor is None and self.widget.parentWidget() is not None:
            colour = surface_colour(self.widget)
            backdrop = None if colour is not None else backdrop_of(self.widget)
            if colour is not None or backdrop is not None:
                self._cover = FadeCover(self.widget, colour, backdrop)
                self._cover.set_level(1.0 - self.value)
        distance = abs((1.0 if open_ else 0.0) - self.value)
        # A new animation each run: reconfiguring a finished one emits stale values first, which flashed
        # the section fully open for a frame before it moved.
        animation = ClockAnimation(self, big="reveal")   # it moves everything below it: the big-motion cadence
        opening, closing = getattr(self.widget, "reveal_ms", (OPEN_MS, CLOSE_MS))
        animation.setDuration(max(1, round((opening if open_ else closing) * distance)))
        animation.setStartValue(float(self.value))
        animation.setEndValue(1.0 if open_ else 0.0)
        animation.setEasingCurve(ease())
        animation.valueChanged.connect(self._step)
        animation.finished.connect(lambda: self._finish(animation))
        self.animation = animation
        animation.start()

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
        self.animation = ClockAnimation(self)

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
        with measured_once():
            full = self.full_height()
        if self.floor is None and self._run_full is not None and full != self._run_full and full > 0:
            # The content changed size while it moves (rows arriving, text re-wrapping): carry on from the
            # height on screen now toward the new full height, instead of jumping to the new size.
            shown = self._shown(self._run_full)
            self.value = max(0.0, min(1.0, shown / (full + self._gap)))
            self._drop_animation()
            self._hold()
            self._apply(self.value)
            self._run(self.target)
            return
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
        with measured_once():
            self._hold_in(layout)

    def _hold_in(self, layout):
        width = max(1, self._width())
        full = self.widget.heightForWidth(width) if self.widget.hasHeightForWidth() else -1
        if self._fixed is not None:
            full = self._fixed
        elif full < 0:
            full = self.widget.sizeHint().height()
        if self._held == (width, full):
            return
        self._held = (width, full)
        layout.setEnabled(True)
        # Inside the widget's own padding, as Qt lays it out: a fold body with 18 px sides held its rows 36 px
        # wider than they land, so rows that fit their width moved at the hand-over.
        layout.setGeometry(QRect(0, 0, width, full).marginsRemoved(self.widget.contentsMargins()))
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

    def _gap_size(self):
        """The layout's spacing next to the widget: a box layout leaves it out for a hidden widget, so hiding a
        widget at the end of a close moved everything below by that much at once (16 px on Hosting)."""
        parent = self.widget.parentWidget()
        layout = parent.layout() if parent is not None else None
        if self.floor is not None or not isinstance(layout, QBoxLayout) or layout.spacing() <= 0:
            return 0
        for index in range(layout.count()):
            other = widget_at(layout, index)
            if other is not None and other is not self.widget and not other.isHidden():
                return layout.spacing()
            # A row laid out beside it (a nested layout, no widget of its own) gets the spacing just the same:
            # Review import's values sit under such a row, and the end of their close snapped by those 4 px.
            inner = layout_at(layout, index) if other is None else None
            if inner is not None and not inner.isEmpty():
                return layout.spacing()
        return 0

    def _shown(self, full):
        """How much room the widget takes in its layout now, its gap included."""
        if self._spacer is not None and self.widget.isHidden():
            return self._spacer.sizeHint().height()
        return min(self.widget.maximumHeight(), full) + self._gap

    def _set_spacer(self, height):
        """Below its gap the widget is hidden and a spacer of the remaining height holds its place (a box layout
        puts no spacing next to a spacer), so the last ``gap`` pixels of a close glide like the rest."""
        layout = self.widget.parentWidget().layout()
        if height is None:
            if self._spacer is not None:
                layout.removeItem(self._spacer)
                self._spacer = None
                layout.invalidate()
            return
        if self._spacer is None:
            self._spacer = QSpacerItem(0, height, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            layout.insertItem(max(0, layout.indexOf(self.widget)), self._spacer)
        else:
            self._spacer.changeSize(0, height, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        layout.invalidate()

    def _apply(self, value):
        full = self.full_height()
        floor = self.floor or 0
        if self.floor is None:
            if self._spacer is None and not self.widget.isHidden():
                # Only a close glides through the gap (a widget hides only once it has folded away).
                self._gap = self._gap_size() if not self.target else 0
            shown = round((full + self._gap) * value)
            if self._gap and shown < self._gap:
                self.widget.setMaximumHeight(0)
                self.widget.setVisible(False)
                self._set_spacer(shown)
            else:
                self._set_spacer(None)
                self.widget.setMaximumHeight(shown - self._gap)
                if self.widget.isHidden():
                    with measured_once():   # Qt lays the content out as it shows; _settle does the page after it
                        self.widget.setVisible(True)
        else:
            self.widget.setMaximumHeight(max(floor, round(floor + (full - floor) * value)))
        with self._kept_above():
            self._settle()
        if self._cover is not None:
            self._cover.follow()
            self._cover.set_level(1.0 - value)
        self._repaint_page()
        self.progress.emit(value)

    def _settle(self):
        """The page around it laid out now (settle_page). A section that moves above what is on screen, on a page
        scrolled past it, leaves that where it is."""
        area = scroll_area_of(self.widget)
        bar = area.verticalScrollBar() if isinstance(area, QScrollArea) else None
        page = area.widget() if bar is not None and bar.value() > 0 else None
        above = page is not None and self.widget.mapTo(area.viewport(), QPoint(0, 0)).y() < 0
        tall = page.height() if above else 0
        settle_page(self.widget)
        if above and page.height() != tall:
            bar.setValue(max(0, bar.value() + page.height() - tall))

    CORNERS = 24   # px: the round corners of the card that ends with the section reach this far above its end

    @contextlib.contextmanager
    def _kept_above(self):
        """What stands above the section doesn't move, so it keeps its pixels while the page is laid out for this frame.
        Qt otherwise draws everything that gets taller anew from its top: the whole page, every frame, which was half of a
        frame at 4K. Only for plain containers (one that draws itself may look different at another height), and only
        in here, right before _repaint_page: a card that gets taller at any other time draws all of itself again, or
        its old round corners would stay."""
        still, holder = [], self.widget.parentWidget()
        while holder is not None and not holder.isWindow() and holder.objectName() != "qt_scrollarea_viewport":
            if not (draws_itself(type(holder)) or holder.testAttribute(Qt.WidgetAttribute.WA_StaticContents)):
                holder.setAttribute(Qt.WidgetAttribute.WA_StaticContents)
                still.append(holder)
            holder = holder.parentWidget()
        try:
            yield
        finally:
            for holder in still:
                if shiboken6.isValid(holder):
                    holder.setAttribute(Qt.WidgetAttribute.WA_StaticContents, False)

    def _repaint_page(self):
        """Whatever moved up into the space the section left is drawn again over the backdrop, every frame,
        so no stale pixels stay behind (the pages are see-through)."""
        page, holders = self.widget.parentWidget(), []
        while page is not None and not page.isWindow() and page.objectName() != "qt_scrollarea_viewport":
            holders.append(page)
            page = page.parentWidget()
        if page is None or page.isWindow():
            (page or self.widget).update()
            return
        # Only what can move: from the section down. Everything above it stays where it is, and drawing a whole 4K
        # page every frame cost 10 ms. When what is above did move (another section up there, a window pulled wider,
        # an answer that arrived), the whole page is drawn.
        top = max(0, self.widget.mapTo(page, QPoint(0, 0)).y() - self.CORNERS)
        place = (page.width(), self.widget.width(), top)
        before, self._place = self._place, place
        if before not in (None, place):
            top = 0
        if top < page.height():
            page.update(QRect(0, top, page.width(), page.height() - top))
        # Each container on the way up too: Qt leaves out what an opaque one covers (a page filled with its colour), so
        # a card in there kept the sides of its old border (25 Dec).
        for holder in holders:
            start = top - holder.mapTo(page, QPoint(0, 0)).y() if top else 0
            if start < holder.height():
                holder.update(QRect(0, max(0, start), holder.width(), holder.height() - max(0, start)))

    def _finish(self, animation):
        if animation is self.animation and animation.endValue() == (1.0 if self.target else 0.0):
            self._land(self.target)

    def _drop_cover(self):
        if self._cover is not None:
            cover, self._cover = self._cover, None
            cover.hide()
            cover.deleteLater()

    def _land(self, open_):
        self.value = 1.0 if open_ else 0.0
        self._drop_cover()
        if self._spacer is not None:
            self._set_spacer(None)
        self._release()
        free = UNLIMITED if self._fixed is None else self._fixed
        if open_:
            self.widget.setMaximumHeight(free)  # free to grow and shrink with its content again
            if self.floor is None:
                self.widget.show()
        elif self.floor is None:
            self.widget.hide()
            self.widget.setMaximumHeight(free)
        else:
            self.widget.setMaximumHeight(self.floor)
        if self._fixed is not None:
            self.widget.setMinimumHeight(self._fixed)
            self._unfixed = False
        parent = self.widget.parentWidget()
        if parent is not None and parent.isVisible():
            # Landing lays the page out now, like every frame of a run. Left to Qt, a section that shows or
            # hides at once (no run: less motion asked for) settled one container per event-loop pass with
            # paints in between: what is below jumped up, back and up again, over stale pixels (23 Dec, Review
            # import's groups, which hid their values with a bare setVisible).
            self._settle()
        self._repaint_page()
        self.progress.emit(self.value)
        (self.opened if open_ else self.closed).emit()


@functools.lru_cache(maxsize=None)
def draws_itself(kind):
    """True for a kind of widget with a paintEvent of Connect's own."""
    return any("paintEvent" in part.__dict__ for part in kind.__mro__ if part.__module__.startswith("sharever_connect"))


def scroll_area_of(widget):
    """The scroll area ``widget`` is shown in, or None."""
    while widget is not None and not widget.isWindow():
        parent = widget.parentWidget()
        if parent is not None and parent.objectName() == "qt_scrollarea_viewport":
            return parent.parentWidget()
        widget = parent
    return None


def settle_page(widget):
    """Lay out every container from ``widget`` up to its page now, innermost first, instead of one level per
    event-loop pass: otherwise the card around a section keeps last frame's height, and its header and rows bob
    inside the spare room."""
    chain = []
    parent = widget.parentWidget()
    while parent is not None and not parent.isWindow() and parent.objectName() != "qt_scrollarea_viewport":
        if parent.layout() is not None:
            chain.append(parent.layout())
        parent = parent.parentWidget()
    # Every level is told now: otherwise a row inside a card is laid out at the card's old height first, and its
    # header gets squeezed for a frame.
    for layout in chain:
        layout.invalidate()
    with measured_once():
        for layout in chain:
            layout.activate()
        fit_page(chain)


def fit_page(chain):
    """A page taller than its scroll area has no spare room: it must grow (or shrink) now, in this frame, not when
    the scroll area gets round to it, or everything on it is squeezed for a frame."""
    page = chain[-1].parentWidget() if chain else None
    viewport = page.parentWidget() if page is not None else None
    if viewport is not None and viewport.objectName() == "qt_scrollarea_viewport":
        area = viewport.parentWidget()
        if getattr(area, "widgetResizable", lambda: False)():
            width = page.width()
            wanted = page.heightForWidth(width) if page.hasHeightForWidth() else page.sizeHint().height()
            height = max(viewport.height(), wanted, page.minimumSizeHint().height())
            if height != page.height():
                page.resize(width, height)


def lay_out_inside(widget):
    """What waits to be laid out in ``widget`` and nothing else, deepest first (a box's request posts its parent's, which
    then runs in the same pass)."""
    for inside in reversed([widget, *widget.findChildren(QWidget)]):
        QApplication.sendPostedEvents(inside, QEvent.Type.LayoutRequest)


def lay_out_now(passes=5):
    """Everything that waits to be laid out, before the next frame is drawn. Wrapped words need their width before
    their height is known, and each pass brings that one container further up: a page opened for the first time took
    four (3 ms in all), and Qt drew a frame after each."""
    for _ in range(passes):
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)


def show_added(widget):
    """What was just put on a page shows itself now. Qt shows a widget added to a visible layout by a queued call of
    its own, which may come after the next frame: the page was drawn once without it."""
    explicit = Qt.WidgetAttribute.WA_WState_ExplicitShowHide
    for added in widget.findChildren(QWidget):
        if added.isHidden() and not added.testAttribute(explicit) and not added.isWindow():
            QApplication.sendPostedEvents(added, QEvent.Type.MetaCall)


_drawing_now = []   # filled while repaint_now draws


class FrameGate(QObject):
    """Asks frame_ready before ``window`` draws, and tells it when it was laid out again (its ``laid_out()``).

    A filter, not the window's own event(): a drawing that fails inside a Python event() takes the whole of
    Connect down on Windows, while from here Qt goes on and the failure is only written down."""

    def __init__(self, window):
        super().__init__(window)
        window.installEventFilter(self)

    def eventFilter(self, window, event):   # noqa: N802 - Qt's name
        kind = event.type()
        if kind == QEvent.Type.UpdateRequest:
            return not frame_ready(window)
        if kind == QEvent.Type.LayoutRequest:   # Qt's layout has already done its part when a filter hears of it
            laid_out = getattr(window, "laid_out", None)
            if laid_out is not None:
                laid_out()
        return False


def frame_ready(window):
    """For a window that is asked to draw (FrameGate): True once everything on it is in its place. Qt draws in
    between: a page being made again showed for a frame without its new cards (they are shown by a queued call of
    their own), then with them squeezed (one container is laid out per pass). So the drawing goes behind what is
    already waiting in this turn of the event loop, and what still waits to be laid out goes before it."""
    if not _drawing_now and not window.__dict__.get("_frame_due"):
        window._frame_due = True
        QApplication.postEvent(window, QEvent(QEvent.Type.UpdateRequest), Qt.EventPriority.LowEventPriority.value)
        return False
    window._frame_due = False
    lay_out_now()
    from .theme import SmoothScroll
    SmoothScroll.take_places_back()
    return True


def repaint_now(widget):
    """``widget.repaint()`` that is on the screen when it returns (frame_ready would put it off)."""
    _drawing_now.append(widget)
    try:
        widget.repaint()
    finally:
        _drawing_now.pop()


def draw_due():
    """Every window draws now what it still has to, instead of behind what waits (frame_ready)."""
    _drawing_now.append(None)
    try:
        QApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
    finally:
        _drawing_now.pop()


class still:   # noqa: N801 - used like a word: "with still(page):"
    """``with still(widget):`` everything changed inside is laid out and drawn as one frame (0.5.6, the owner: "the
    app jumps on every click"). Qt lays a page out one level per pass, with paints in between: cards rebuilt at the
    same size still showed up low, short or empty for a frame, and a page that was empty for that long lost its
    place. What the player looks at stays where it is on screen, also when something above it grows or goes."""

    def __init__(self, widget):
        self.widget = widget
        self.held = False

    def __enter__(self):
        widget = self.widget
        if not widget.isVisible() or not widget.updatesEnabled():
            return self   # nobody sees it, or an outer still() draws it
        self.held = True
        self.area = scroll_area_of(widget) or (widget if isinstance(widget, QScrollArea) else None)
        self.value = self.area.verticalScrollBar().value() if self.area is not None else 0
        self.marks = self._marks() if self.value > 0 else ()
        widget.setUpdatesEnabled(False)
        return self

    def _marks(self):
        """What stands at the top of the view, from the innermost widget to the page, with its place in it."""
        viewport = self.area.viewport()
        found = []
        at = viewport.childAt(viewport.width() // 2, 24)
        while at is not None and at is not viewport:
            found.append((at, at.mapTo(viewport, QPoint(0, 0)).y()))
            at = at.parentWidget()
        return found

    def __exit__(self, *_):
        if not self.held:
            return False
        import shiboken6
        widget = self.widget
        if not shiboken6.isValid(widget):
            return False
        try:
            show_added(widget)
            lay_out_now(2)
            settle_page(widget)
            lay_out_now()
            if self.area is not None and shiboken6.isValid(self.area) and self.value > 0:
                bar, viewport = self.area.verticalScrollBar(), self.area.viewport()
                bar.setValue(self.value)
                mark = next(((at, y) for at, y in self.marks if shiboken6.isValid(at) and at.isVisible()), None)
                if mark is not None:
                    bar.setValue(bar.value() + mark[0].mapTo(viewport, QPoint(0, 0)).y() - mark[1])
        finally:
            widget.setUpdatesEnabled(True)
        return False


def in_one_frame(method):
    """For a page's method that builds a list again: all of it is drawn as one frame (still)."""
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with still(self if isinstance(self, QWidget) else self.widget):
            return method(self, *args, **kwargs)
    return run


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

    PERIOD_MS = MOTION["sweep"]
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

    @ends_painters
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

    @ends_painters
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
    """Mossort's switch (40 x 20 track, 12 px knob, radius 10): the knob glides and the colours fade in
    220 ms. Still a checkbox underneath, for the keyboard (Space) and screen readers."""

    def __init__(self, title):
        super().__init__()
        from .theme import Tween
        self.setAccessibleName(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFixedSize(46, 30)
        self.knob = Tween(self, 0.0, "switch")
        self.hover = Tween(self, 0.0, "press")
        self.knob.changed.connect(self.update)
        self.hover.changed.connect(self.update)
        self.toggled.connect(lambda on: self.knob.to(1.0 if on else 0.0, animate=self.isVisible()))
        from .theme import add_grip
        add_grip(self)

    def setChecked(self, on):
        """Set under blocked signals, ``toggled`` never comes: the knob is moved here, also in mid-glide."""
        super().setChecked(on)
        if self.knob.target != (place := 1.0 if self.isChecked() else 0.0):
            self.knob.to(place, animate=False)

    def follow(self, other):
        """Stand in for ``other``, the switch of the same thing in a list that was just built again: the knob goes on
        from where it was, so a press that rebuilds its own row still glides."""
        if other is None or other is self:
            return
        here = 1.0 if self.isChecked() else 0.0
        if other.knob.value != here:
            self.knob.to(other.knob.value, animate=False)
            self.knob.to(here)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.hover.to(1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.hover.to(0.0)

    def paintEvent(self, event):
        from .theme import Switch
        Switch.paintEvent(self, event)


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
            if isinstance(control, Toggle) and "&" not in title:   # a buddy makes "&" a shortcut mark
                self.title.setBuddy(control)

    def add(self, control):
        self.controls.addWidget(control)
        return control

    def why(self, text):
        """An (i) before the control: the reason behind the setting, on hover or click (21 Dec: the visible
        line says what On does and the default; only the why goes behind the (i))."""
        self.why_hint = Hint(text)
        self.why_hint.setText("i")
        self.why_hint.setAccessibleName("Why")
        self.controls.insertWidget(0, self.why_hint, 0, Qt.AlignmentFlag.AlignVCenter)
        return self.why_hint

    def lead(self, glyph, tone="accentHighlight"):
        """A 32 px icon tile before the words; it starts where the group's title starts (design review 10)."""
        self.tile = IconTile(glyph, 32, tone)
        self.layout().insertWidget(0, self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
        return self.tile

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
    outer = Column(box)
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
    layout = Column(body)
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
    to the last word, so when the words wrap the last word and the "?" go to the next line together.
    ``centred``: the words stand in the middle (a column's head), the "?" still after the last one."""

    GAP = 5
    centred = False
    JOINER = "⁠"   # word joiner: no line break between the last word and the room kept for the "?"

    def __init__(self, text, tip, role="small"):
        super().__init__()
        self.words = ""
        self.lines = []
        self.heights = {}   # what heightForWidth found: Qt asks thousands of times while a page is laid out
        self.text_label = label("", role)
        self.text_label.setParent(self)
        self.mark = hint(tip)
        self.mark.setParent(self)
        self.mark.setVisible(bool(tip))   # words that come later bring their "?" (set_tip)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setText(text)

    def centre(self):
        self.centred = True
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.place()
        return self

    def text(self):
        return self.words

    def set_tip(self, tip):
        self.mark.tip_text = tip or ""
        self.mark.setAccessibleDescription(self.mark.tip_text)
        self.show_mark(bool(tip))

    def show_mark(self, on):
        """The "?" comes or goes, and its room after the last word with it: no gap where it isn't."""
        if on == self.mark.isHidden():
            self.mark.setVisible(on)
            self.place()
            self.updateGeometry()

    def setText(self, text):
        self.words = text or ""
        self.heights.clear()
        self.text_label.setAccessibleName(self.words)
        self.place()
        self.updateGeometry()

    def metrics(self):
        self.text_label.ensurePolished()
        return self.text_label.fontMetrics()

    def room(self):
        return 0 if self.mark.isHidden() else self.GAP + self.mark.width()

    def filler(self):
        """Stand-in characters as wide as the room kept for the "?" (a little wider)."""
        room = self.room()
        return "0" * (room // max(1, self.metrics().horizontalAdvance("0")) + 1) if room else ""

    def split(self, width):
        """The words in lines that fit ``width``; the last one still has room for the "?" after it."""
        whole = paired(self.words) + self.JOINER + self.filler()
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
        x = self.end_of_words() + self.GAP
        if self.centred:   # a narrow column: words and "?" move aside together, never into each other
            aside = min(max(0, x + self.mark.width() - width), self.end_of_words() - metrics.horizontalAdvance(self.lines[-1]))
            self.text_label.resize(self.text_label.width() - 2 * aside, height)
            x = self.end_of_words() + self.GAP
        y = last_top + (line_height - self.mark.height()) // 2
        self.mark.move(min(x, max(0, width - self.mark.width())), max(0, y))

    def end_of_words(self):
        """Where the last word ends, in this widget's coordinates: for layout tests."""
        margins = self.text_label.contentsMargins()
        words = self.metrics().horizontalAdvance(self.lines[-1])
        aside = max(0, (self.text_label.width() - margins.left() - margins.right() - words) // 2) if self.centred else 0
        return margins.left() + aside + words

    def sizeHint(self):
        # Exactly what split() needs for one line, so the words never wrap at their own size.
        width = self.metrics().horizontalAdvance(self.words + self.JOINER + self.filler()) + 2
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):
        return QSize(min(self.sizeHint().width(), 80), self.mark.height())

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        self.text_label.ensurePolished()
        margins = self.text_label.contentsMargins()
        key = (width, self.text_label.font().key(), self.room(), self.mark.height(),
               margins.left(), margins.top(), margins.right(), margins.bottom())
        height = self.heights.get(key)
        if height is None:
            if len(self.heights) > 64:   # a window being pulled wider and narrower
                self.heights.clear()
            height = self.heights[key] = max(self.block_height(self.split(width)), self.mark.height())
        return height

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

    def click(self):
        """As a button's click: what a press does."""
        self.clicked.emit()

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
    """The window's background, behind the top bar, the sidebar and the pages: one surface, the canvas
    (#09090B), so the window reads as one piece at every size (STOPS). No blur, no lines.

    Painted once per size into a pixmap, so scrolling and animations above it cost nothing."""

    # 20 Dec (the owner, maximized: the sidebar and the top bar were another colour than the pages, with a seam
    # beside the sidebar): one surface, the canvas, under the whole window. The glow's gradient stays in the
    # tokens; the window no longer paints it, so nothing can show a band at any size.
    STOPS = ((0.0, TOKENS["season"]["canvas"]), (1.0, TOKENS["season"]["canvas"]))
    # Windows on some PCs shows this one exact colour as a hole (black, see-through to screen capture), and the
    # gradients below land on it along a diagonal: those pixels are nudged one step of blue, which nobody can see.
    HOLE = 0xFF0D0B0C
    NUDGED = "#0D0B0D"

    # the owner chose 240 Hz scrolling over the glow behind the pages (16 Dec): the pages are plain canvas, opaque,
    # so Qt scrolls them by moving their pixels and paints only the newly shown strip. The glow stays in the top
    # bar and the sidebar and fades into the canvas over FEATHER px before the pages' edge, so no seam shows.
    FEATHER_SIDE = 56
    FEATHER_TOP = 28

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.cache = QPixmap()
        # The gradient alone (holes nudged), made once per size: the slow part. One window-sized picture only:
        # a QImage copy beside it, and a third copy with the plain area painted on, held 41 MB at 2560 x 1392 and
        # 100 MB at 4K (all-PC pass, 20 Dec).
        self.base_picture = QPixmap()
        self.plain = None   # the widget whose area is plain canvas (the window's page stack)

    def keep_plain(self, widget):
        """``widget``'s area is plain canvas in the picture, faded in from the glow around it."""
        self.plain = widget
        widget.installEventFilter(self)
        self.cache = QPixmap()

    @property
    def base(self):
        """The gradient picture, or None before the first one (its size and ratio say what it was made for)."""
        return None if self.base_picture.isNull() else self.base_picture

    def flat(self):
        """True while every stop is the canvas: the plain area then looks exactly like the rest, so the picture
        with it painted on is the gradient picture itself (shared, not copied)."""
        from .theme import color
        canvas = QColor(color("canvas"))
        return all(QColor(stop) == canvas for _at, stop in self.STOPS)

    def plain_rect(self):
        widget = self.plain
        if widget is None or not shiboken6.isValid(widget) or not widget.isVisible() and not widget.isVisibleTo(self):
            return None
        return QRect(widget.mapTo(self, QPoint(0, 0)), widget.size())

    def eventFilter(self, watched, event):
        if watched is self.plain and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self.cache = QPixmap()
            self.update()
        return False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.cache = QPixmap()

    @ends_painters
    def nudge_holes(self, image):
        holes = image.createMaskFromColor(self.HOLE, Qt.MaskMode.MaskOutColor)
        if holes.size().isValid():
            ratio = image.devicePixelRatio()
            image.setDevicePixelRatio(1)           # mask and fill in plain device pixels
            painter = QPainter(image)
            painter.setClipRegion(QRegion(QBitmap.fromImage(holes)))
            painter.fillRect(image.rect(), QColor(self.NUDGED))
            painter.end()
            image.setDevicePixelRatio(ratio)

    @ends_painters
    def render_background(self):
        """The whole picture. The gradient is made once per size (about 12 ms at 2560 x 1440); when only the
        pages' area moved (the sidebar folding, build13) the picture is that gradient copied, with the plain
        area and its feathered edges painted on: their bands are small, so the holes are looked for there only."""
        from .theme import blit, color, dithered_gradient
        ratio = self.devicePixelRatioF()
        size = self.size() * ratio
        if self.base is None or self.base.size() != size or self.base.devicePixelRatio() != ratio:
            if self.flat():
                # One colour: exactly the canvas, no dither (its noise put pixels one step off the canvas).
                image = QImage(size, QImage.Format.Format_RGB32)
                image.fill(color("canvas"))
            else:
                # Dithered, so the long dark run from #1A0A0C to the canvas shows no steps.
                image = dithered_gradient(size.width(), size.height(), QPointF(0, 0),
                                          QPointF(size.width(), size.height()), self.STOPS)
            image.setDevicePixelRatio(ratio)
            self.nudge_holes(image)
            self.base_picture = QPixmap.fromImage(image)
            self.base_picture.setDevicePixelRatio(ratio)
            del image
        area = self.plain_rect()
        if area is None or self.flat():
            return self.base_picture
        picture = self.base_picture.copy()
        picture.setDevicePixelRatio(ratio)
        painter = QPainter(picture)
        self.paint_plain_area(painter, area)
        painter.end()
        return picture

    @ends_painters
    def warm_straight(self):
        """Draw the background the way a fold draws it, once, off screen and while nothing moves: the first such
        drawing in a run cost 10 ms (the first fold's first frame at 4K), the next ones 1.5 ms."""
        from .theme import blit
        ratio = self.devicePixelRatioF()
        if self.base is None or self.base.size() != self.size() * ratio:
            self.cache = self.render_background()
        scratch = QImage(self.base_picture.size(), QImage.Format.Format_RGB32)
        scratch.setDevicePixelRatio(ratio)
        painter = QPainter(scratch)
        try:
            blit(painter, self.base_picture)
            area = self.plain_rect()
            if area is not None:
                self.paint_plain_area(painter, area)
        finally:
            painter.end()

    def paint_plain_area(self, painter, area):
        """The plain canvas over ``area`` and its feathered edges, on a painter that already shows the gradient."""
        from .theme import blit, color
        painter.setPen(Qt.PenStyle.NoPen)
        painter.fillRect(QRectF(area), color("canvas"))
        for piece, x, y in self.plain_edges(area):
            blit(painter, piece, x, y)

    def plain_edges(self, area):
        """The two feathered bands around ``area`` (above it and left of it), kept while ``area`` stays put."""
        ratio = self.devicePixelRatioF()
        key = (QRect(area), ratio, self.base.cacheKey() if self.base is not None else 0)
        kept = getattr(self, "_edges", None)
        if kept is not None and kept[0] == key:
            return kept[1]
        pieces = []
        side, top = self.FEATHER_SIDE, self.FEATHER_TOP
        for band in (QRectF(area.left() - side, area.top() - top, area.width() + side, top),
                     QRectF(area.left() - side, area.top(), side, area.height())):
            device = QRect(math.floor(band.left() * ratio), math.floor(band.top() * ratio), 0, 0)
            device.setRight(math.ceil(band.right() * ratio) - 1)
            device.setBottom(math.ceil(band.bottom() * ratio) - 1)
            device = device.intersected(self.base.rect())
            if device.isEmpty():
                continue
            piece = self.base.copy(device).toImage()
            piece.setDevicePixelRatio(ratio)
            self.paint_plain(piece, area, QPointF(device.x() / ratio, device.y() / ratio))
            self.nudge_holes(piece)   # after the fade: it crosses that colour too
            pieces.append((piece, device.x() / ratio, device.y() / ratio))
        self._edges = (key, pieces)
        return pieces

    @ends_painters
    def paint_plain(self, image, area, origin=QPointF(0, 0)):
        """The pages' area in plain canvas, and the glow fading into it: a soft band left of it (the sidebar's
        edge) and above it (under the top bar's line), and a quarter circle where the two meet. ``image`` starts
        at ``origin`` (logical pixels)."""
        from .theme import color
        canvas = color("canvas")

        def ramp(gradient):
            for at in range(0, 11):   # smoothstep, so the band has no visible start or end
                t = at / 10
                shade = QColor(canvas)
                shade.setAlphaF(t * t * (3 - 2 * t))
                gradient.setColorAt(1 - t, shade)
            return gradient

        painter = QPainter(image)
        painter.translate(-origin)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.fillRect(QRectF(area), canvas)
        side, top = self.FEATHER_SIDE, self.FEATHER_TOP
        left = QRectF(area.left() - side, area.top(), side, area.height())
        painter.fillRect(left, ramp(QLinearGradient(left.right(), 0, left.left(), 0)))
        above = QRectF(area.left(), area.top() - top, area.width(), top)
        painter.fillRect(above, ramp(QLinearGradient(0, above.bottom(), 0, above.top())))
        painter.save()
        painter.translate(area.left(), area.top())
        painter.scale(1.0, top / side)   # a quarter ellipse, as wide as the side band and as tall as the top one
        painter.fillRect(QRectF(-side, -side, side, side), ramp(QRadialGradient(QPointF(0, 0), side)))
        painter.restore()
        painter.end()

    @ends_painters
    def paintEvent(self, event):
        # Drawn whole, 1:1 in device pixels; Qt's own clip to the dirty area (in device pixels) keeps it to that.
        # A sub-rectangle at a fractional ratio (150 %) went through Qt's scaling path, which left black streaks
        # on some PCs, and even the whole picture through the painter's scale was three times slower.
        from .theme import blit
        ratio = self.devicePixelRatioF()
        size = self.size() * ratio
        painter = QPainter(self)
        if not self.cache.isNull() and self.cache.size() == size:
            blit(painter, self.cache)
            return
        if self.base is None or self.base.size() != size or self.base.devicePixelRatio() != ratio:
            self.cache = self.render_background()
            blit(painter, self.cache)
            return
        # Only the pages' area moved (the sidebar folding): the gradient and the plain area go straight onto the
        # dirty area. Making the whole picture again at every step copied 32 MB a frame at 4K (11 ms of a fold
        # frame, build14 feedback); it is made again only when something asks for it (render_background).
        blit(painter, self.base_picture)
        area = self.plain_rect()
        if area is not None and not self.flat():
            self.paint_plain_area(painter, area)


def refit_parents(child):
    """``child``'s height changed with its width (inside its resizeEvent): every layout above it forgets the
    heights it measured for its width (box layouts keep them per width while wrapped lines are about) and lays
    out again, up to the scroll area, so what holds it grows or shrinks with it."""
    if not shiboken6.isValid(child):
        return

    def forget(layout):
        layout.invalidate()
        for index in range(layout.count()):
            inner = layout_at(layout, index)
            if inner is not None:
                forget(inner)

    chain, widget = [], child.parentWidget()
    while widget is not None and not widget.isWindow():
        chain.append(widget)
        if widget.inherits("QAbstractScrollArea"):
            break
        widget = widget.parentWidget()
    for widget in chain:
        if widget.layout() is not None:
            forget(widget.layout())
        widget.updateGeometry()
    for widget in chain:
        if widget.layout() is not None:
            widget.layout().activate()


def fresh_layouts(root):
    """``root`` and everything in it polished (the theme's fonts on), and every layout under it made to measure
    again. A layout inside a hidden widget never hears that a child's words changed: Qt asks it to lay out again
    only while it is visible, so a popup or a folded part measured later got the old, stale heights (build20:
    the account menu's Invisible hint was cut in half; the sidebar's name and status ran into each other). Call
    it once, before measuring something that was hidden; never per frame."""
    if root is None or not shiboken6.isValid(root):
        return
    root.ensurePolished()
    for widget in (root, *root.findChildren(QWidget)):
        layout = widget.layout()
        if layout is not None:
            layout.invalidate()
        widget.updateGeometry()


class FoldCover(QWidget):
    """A still picture of ``widget`` laid over the room ``place()`` gives (in ``parent``): the part the picture
    doesn't reach is plain canvas. The window's sidebar fold uses it for the open page (Window.start_fold_cover)."""

    def __init__(self, widget, parent, place, shift=None):
        super().__init__(parent)
        self.widget = widget
        self.place = place
        self.shift = shift   # () -> x offset of the picture in the room: the page's column re-centring as it goes
        self.picture = self.flat(widget.grab())
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.follow()
        self.show()
        self.raise_()

    def follow(self):
        room = self.place()
        if room != self.geometry():
            self.setGeometry(room)

    @staticmethod
    @ends_painters
    def flat(picture):
        """The page's picture laid on the canvas once, opaque: each frame is then a plain copy instead of a fill and
        a blend of a 4K picture (3 ms a frame of the sidebar fold at 150 %)."""
        from .theme import color
        ratio = picture.devicePixelRatio()
        image = QImage(picture.size(), QImage.Format.Format_RGB32)
        image.setDevicePixelRatio(ratio)
        # At the picture's own pixel ratio: on a plain image a 150 % picture was drawn at two thirds of its size,
        # so the page shrank while the sidebar folded and grew back at the end (build16, the owner's 4K video).
        image.fill(color("canvas"))
        painter = QPainter(image)
        painter.drawPixmap(0, 0, picture)
        painter.end()
        flat = QPixmap.fromImage(image)
        flat.setDevicePixelRatio(ratio)
        return flat

    @ends_painters
    def paintEvent(self, event):
        from .theme import blit, color
        painter = QPainter(self)
        ratio = self.devicePixelRatioF()
        if self.picture.width() < self.width() * ratio - 0.5 or self.picture.height() < self.height() * ratio - 0.5:
            painter.fillRect(self.rect(), color("canvas"))   # the room is wider than the picture: canvas beyond it
        dx = self.shift() if self.shift is not None else 0
        if dx:
            painter.fillRect(self.rect(), color("canvas"))
        blit(painter, self.picture, dx, 0)

    def close_cover(self):
        self.hide()
        self.deleteLater()


class HoverFill(QObject):
    """Paints a clickable card (a world card, a Help topic): its fill fades to the hover colour while the
    pointer is over it, and nothing else changes: no border, no size. Moving across the card's own buttons and
    words keeps it lit (Qt sends the card no Leave for its children), so nothing flashes on the way."""

    def __init__(self, widget, rest="#171415", hover="#221D1E", border="rgba(255,255,255,0.09)", radius=16):
        super().__init__(widget)
        from .theme import Tween, color
        self.widget = widget
        self.rest, self.hover_colour, self.border = color(rest), color(hover), color(border)
        self.radius = radius
        self.level = Tween(self, 0.0, "press")
        self.level.changed.connect(lambda _value: widget.update())
        widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        widget.installEventFilter(self)

    def follow(self, other):
        """Take over from the card this one stands in for, under the same pointer."""
        self.level.to(1.0 if other.widget.underMouse() else 0.0, animate=False)

    @ends_painters
    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.Enter:
            if watched.isEnabled():
                self.level.to(1.0)
        elif kind == QEvent.Type.Leave:
            self.level.to(0.0)
        elif kind == QEvent.Type.Hide:
            self.level.to(0.0, animate=False)
        elif kind == QEvent.Type.Paint:
            from .theme import mix
            painter = QPainter(watched)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(self.border, 1))
            painter.setBrush(mix(self.rest, self.hover_colour, self.level.value))
            painter.drawRoundedRect(QRectF(watched.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.radius, self.radius)
        return False


class Collapsible(QFrame):
    """A card whose body opens from a full-width header button."""

    toggled = Signal(bool)

    def __init__(self, title, body, expanded=False):
        super().__init__()
        self.setObjectName("card")
        layout = Column(self)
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
        """The chevron turns from pointing down to pointing up as the body opens (Mossort's rows)."""
        angle = round(90 + 180 * value)
        if angle != getattr(self, "_angle", None):
            self._angle = angle
            self.header.setIcon(chevron_icon(angle, "secondary", 18))


class IconTile(QLabel):
    """Mossort's rounded icon tile at the start of a row: a crimson glyph on a faint crimson square. At most
    TILE_MAX (44 px) with an 18 px glyph, Mossort's; smaller tiles a 16 px glyph (build11: half the tile was
    too big, 26 px glyphs on 52 px tiles)."""

    def __init__(self, name, size=36, tone="accentHighlight"):
        super().__init__()
        self.setObjectName("iconTile")
        size = min(size, TILE_MAX)
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.glyph, self.tone = 18 if size >= TILE_MAX else 16, tone
        self.set_icon(name)

    def set_icon(self, name):
        self.setPixmap(icon(name, self.tone, self.glyph).pixmap(self.glyph, self.glyph))


class RowHeader(QFrame):
    """The clickable top of an AccordionRow. A frame, not a button: a button sizes itself for one line of text
    and ignores the layout inside it, which squeezed two-line rows."""

    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("rowHeader")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        from .popover import Motion
        self.shade = Motion(self, 0.0)   # the hover background fades in 120 ms (design spec A)
        self.shade.changed.connect(lambda _value: self.update())
        self.live = True

    def set_live(self, on):
        """Whether a click does anything here: without it the row has no hand, no hover and takes no click."""
        if on == self.live:
            return
        self.live = on
        self.setCursor(Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.ArrowCursor)
        self.shade.to(1.0 if on and self.underMouse() else 0.0, 120, "out")

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.live:
            self.shade.to(1.0, 120, "out")

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.shade.to(0.0, 120, "out")

    @ends_painters
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.shade.value > 0.001:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, round(9 * self.shade.value)))
            painter.drawRoundedRect(QRectF(self.rect()), 14, 14)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self.live and event.button() == Qt.MouseButton.LeftButton \
                and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, event):
        if self.live and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clicked.emit()
            return
        super().keyPressEvent(event)


class PreparesFold:
    """A folding card's pictures made ahead: when the pointer comes onto its header (as soon as nothing moves)
    and when its page has settled after opening, so the click only starts the fold (design, round 3)."""

    pictured = True   # False: it always folds live. The pictures move everything below the card across the whole
                      # page, so a fold with something else beside it (the Builder's chat) can't use them.

    def eventFilter(self, watched, event):
        # The pointer on the header: both fold pictures are made as soon as nothing moves (its hover fade
        # first), so a click starts the fold at once.
        if watched is self.header and event.type() == QEvent.Type.Enter:
            self.prepare_soon()
        return False

    def prepare_soon(self):
        # After the header's own hover fade has begun (a short pause), then whenever nothing moves.
        if not FOLD_SNAPSHOT or not self.pictured or PREPARED.has(self) or self._shot is not None:
            return
        QTimer.singleShot(PREPARE_AFTER_MS, self, self._prepare_when_idle)

    def _prepare_when_idle(self):
        from .frame_clock import when_idle
        when_idle(("prepare fold", id(self)), self._prepare)

    def _prepare(self):
        try:
            if not PREPARED.has(self) and self._shot is None:
                FoldShot.prepare(self)
        except RuntimeError:   # gone meanwhile
            pass


class AccordionRow(PreparesFold, QWidget):
    """A row of a section card that opens in place (Mossort's ExpandableRow): an icon tile, a title and one
    line of detail, a chevron that turns from down to up, and a body that slides open under the title with the
    same Reveal motion as every other section."""

    toggled = Signal(bool)

    def __init__(self, glyph, title, detail="", body=None, expanded=False, head=None,
                 head_margins=(10, 12, 12, 12), body_margins=(70, 0, 12, 12)):
        """``head``: a widget of its own in place of the icon tile, title and detail, as FoldCard's (a mod's row in
        the Builder's pack)."""
        super().__init__()
        layout = Column(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = RowHeader()
        self.header.setAccessibleName(title)
        top = QHBoxLayout(self.header)
        top.setContentsMargins(*head_margins)
        top.setSpacing(16 if head is None else 12)
        if head is None:
            top.addWidget(IconTile(glyph), 0, Qt.AlignmentFlag.AlignTop)
            words = QVBoxLayout()
            words.setSpacing(2)
            self.title = label(title, "row-heading", wrap=True)
            self.detail = label(detail, "small", wrap=True)
            show_if(self.detail, bool(detail))
            words.addWidget(self.title)
            words.addWidget(self.detail)
            top.addLayout(words, 1)
        else:
            top.addWidget(head, 1)
        from .popover import Chevron
        self.chevron = Chevron(16, box=18)   # turns 180° in 200 ms with the same click (build9 feedback)
        top.addWidget(self.chevron, 0, Qt.AlignmentFlag.AlignVCenter if head is None else Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.header)
        self.body = body if body is not None else QWidget()
        self.body.setContentsMargins(*body_margins)   # under the title, past the tile
        layout.addWidget(self.body)
        self._expanded = expanded
        self.motion = Reveal.of(self.body)
        self.motion.progress.connect(self._turn)
        self.motion.set_open(expanded, animate=False)
        self._turn(1.0 if expanded else 0.0)
        self.chevron.set_open(expanded, animate=False)
        self.header.clicked.connect(lambda: self.set_expanded(not self._expanded))
        self.header.installEventFilter(self)

    @property
    def expanded(self):
        return self._expanded

    def set_detail(self, text):
        self.detail.setText(text)
        self.detail.setVisible(bool(text))

    def set_openable(self, on):
        """Whether there is anything inside. Without it: no arrow (its room stays, so what stands beside it stays
        in line with the other rows), no hover, and a click does nothing."""
        policy = self.chevron.sizePolicy()
        if not policy.retainSizeWhenHidden():
            policy.setRetainSizeWhenHidden(True)
            self.chevron.setSizePolicy(policy)
        set_shown(self.chevron, on)
        self.header.set_live(on)
        if not on:
            self.set_expanded(False, animate=False)

    _shot = None   # FoldShot while it folds from pictures

    def set_expanded(self, expanded, animate=True):
        if expanded == self._expanded:
            return
        shot = self._shot
        if not animate and shot is not None:
            shot.end()
            shot = None
        if animate and shot is None and FOLD_SNAPSHOT and self.pictured:
            shot = self._shot = FoldShot.begin(self)
        if animate and shot is None:   # it folds live (125 and 150 %): never under the picture of a page sliding in
            SwapSlide.end_over(self)
        self._expanded = expanded
        self.header.setAccessibleDescription("Open" if expanded else "Closed")
        if shot is not None:
            shot.turn(expanded)
        else:
            self.motion.set_open(expanded, animate=animate)
        self.chevron.set_open(expanded, animate=animate)
        self.toggled.emit(expanded)

    def _turn(self, value):
        # The chevron turns on its own 200 ms motion (Chevron), started with the fold; this only follows it.
        self._angle = round(90 + 180 * value)


FOLD_INSET = 20 + 36 + 14 - 16


FOLD_SNAPSHOT = True   # round 3: a FoldCard in a scroll area folds from two pictures (FoldShot)
FOLD_OPEN_REDUCED = FOLD_CLOSE_REDUCED = 220   # a fold's open and close at the reduced cadence: alike (build12)
FOLD_STRIP_MS = 2.0
PREPARE_AFTER_MS = 120   # the pointer on a group's header: its fold pictures are made this long after    # the end state is drawn a few strips a frame, about this long
FOLD_EDGE = 20         # the card's bottom edge (corners, border, the last row's padding) rides along whole


class _Prepared(QObject):
    """FoldShot pictures made ahead, per card, with what they were made for. Any paint inside the scroll area
    over the pictured part (a row changing, a toggle moving), a scroll or a resize makes them stale."""

    def __init__(self):
        super().__init__()
        self.shots = {}   # id(card) -> (card, area, viewport, top, scroll, size, card y, pictures, heights, height)
        self.busy = False
        self.watching = False

    def keep(self, card, area, viewport, top, pictures, heights, height):
        self.shots[id(card)] = (card, area, viewport, top, area.verticalScrollBar().value(), viewport.size(),
                                card.mapTo(viewport, QPoint(0, 0)).y(), pictures, heights, height)
        if not self.watching:
            QApplication.instance().installEventFilter(self)
            self.watching = True

    def has(self, card):
        return id(card) in self.shots

    def take(self, card, area, viewport, top):
        entry = self.shots.pop(id(card), None)
        if entry is None:
            return None
        kept, kept_area, kept_viewport, kept_top, scroll, size, y, pictures, heights, height = entry
        if (kept is not card or kept_area is not area or kept_viewport is not viewport or kept_top != top
                or area.verticalScrollBar().value() != scroll or viewport.size() != size
                or card.mapTo(viewport, QPoint(0, 0)).y() != y or card.height() != heights.get(card.expanded)):
            return None
        return pictures, heights, height

    def forget(self, card):
        self.shots.pop(id(card), None)

    def eventFilter(self, watched, event):
        if self.busy or not self.shots or event.type() != QEvent.Type.Paint or not watched.isWidgetType():
            return False
        for key, entry in list(self.shots.items()):
            card, viewport, top = entry[0], entry[2], entry[3]
            try:
                if watched is viewport or viewport.isAncestorOf(watched):
                    corner = watched.mapTo(viewport, event.rect().topLeft())
                    if corner.y() + event.rect().height() > top and not card.header.isAncestorOf(watched) \
                            and watched is not card.header:
                        self.shots.pop(key, None)
            except RuntimeError:
                self.shots.pop(key, None)
        return False


PREPARED = _Prepared()


def whole_ratio(widget):
    """True when ``widget`` is drawn at a whole number of device pixels per pixel (100 %, 200 %). At 125 %,
    150 % or 175 % a page drawn into a picture by parts (QWidget.render with a region) doesn't line up with
    the page Qt draws: edges land half a pixel off and parts of the next row show where they shouldn't."""
    ratio = widget.devicePixelRatioF()
    return abs(ratio - round(ratio)) < 1e-3


class FoldShot(QWidget):
    """A FoldCard opening or closing, drawn from two pictures over the backdrop (round 3: no layout per frame).

    On the click the part of the scroll area below the card's header is drawn once as it is, the card is put
    in its new state and laid out once, and drawn again. Every frame then lays the card's open picture, cut at
    the height the run has reached, with its bottom edge riding on that cut, and everything below the card
    (from the folded picture) moved down by the same amount: three copies, no layout, no widget painted.
    The real widgets are already where they end, so when the run lands the pictures just go away; a scroll, a
    resize or a change of page ends it at once. A second click turns it round from where it is."""

    def __init__(self, card, area, viewport, top, before, height):
        SwapSlide.end_over(card)
        super().__init__(viewport)
        self.card, self.area, self.viewport = card, area, viewport
        self.top = top                  # in the viewport
        self.offset = card.mapTo(viewport, QPoint(0, 0)).y() - top   # the card's top, in this picture
        self.before = before
        self.pictures = {}
        self.heights = {}
        self.depth = height             # the pictures' height (logical)
        self.value = 1.0 if card.expanded else 0.0
        self.heights[card.expanded] = card.height()
        self.pictures[card.expanded] = before
        self.animation = None
        # The end state drawn over the backdrop exactly as the window draws it (a few strips a frame): the
        # run's last frame is that picture, so the hand-over to the real page changes no pixel.
        self.final = None
        self.final_rows = 0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setGeometry(0, top, viewport.width(), viewport.height() - top)
        self.bar = area.verticalScrollBar()
        self.scroll = self.bar.value()
        self.bar.valueChanged.connect(self._moved)
        viewport.installEventFilter(self)
        self.hide()

    @classmethod
    def begin(cls, card):
        """The picture of the card as it is now, or None when it can't fold this way (not on screen, motion
        reduced, inside no scroll area, its own motion half-way, or a scaling that isn't a whole number).

        build11 at 150 %: the pictures came out offset from the page, so a closing group left a dark band in
        the gaps and pieces of the next row below its edge (the "grey square"). There the group folds live,
        like every other section: the real widgets each frame, nothing drawn ahead."""
        if reduces_motion() or not card.isVisible() or card.motion.running or not whole_ratio(card):
            return None
        viewport = card.parentWidget()
        while viewport is not None and viewport.objectName() != "qt_scrollarea_viewport":
            viewport = viewport.parentWidget()
        if viewport is None:
            return None
        area = viewport.parentWidget()
        page = getattr(area, "widget", lambda: None)()
        if page is None or backdrop_of(viewport) is None:
            return None
        top = max(0, card.header.mapTo(viewport, QPoint(0, card.header.height())).y())
        if top >= viewport.height() - 1:
            return None
        prepared = PREPARED.take(card, area, viewport, top)
        if prepared is not None:   # both pictures made ahead (pointer on the header, or idle): the click only starts
            pictures, heights, height = prepared
            shot = cls(card, area, viewport, top, pictures[card.expanded], height)
            shot.pictures.update(pictures)
            shot.heights.update(heights)
            return shot
        height = viewport.height() - top + card.motion.full_height() + 2 * FOLD_EDGE
        return cls(card, area, viewport, top, cls.picture(page, viewport, top, height), height)

    @classmethod
    def prepare(cls, card):
        """Make both of the card's pictures now, while nothing moves: the other state is laid out, drawn and
        laid back, all before Qt paints again, so nothing shows. The click then only starts the fold."""
        if (reduces_motion() or not card.isVisible() or card.motion.running or card._shot is not None
                or not whole_ratio(card)):
            return False
        SwapSlide.end_over(card)
        viewport = card.parentWidget()
        while viewport is not None and viewport.objectName() != "qt_scrollarea_viewport":
            viewport = viewport.parentWidget()
        if viewport is None:
            return False
        area = viewport.parentWidget()
        page = getattr(area, "widget", lambda: None)()
        if page is None:
            return False
        top = max(0, card.header.mapTo(viewport, QPoint(0, card.header.height())).y())
        if top >= viewport.height() - 1:
            return False
        bar = area.verticalScrollBar()
        scroll = bar.value()
        state = card.expanded
        height = viewport.height() - top + card.motion.full_height() + 2 * FOLD_EDGE
        PREPARED.busy = True
        try:
            pictures, heights = {state: cls.picture(page, viewport, top, height)}, {state: card.height()}
            card.motion.set_open(not state, animate=False)
            cls.settle(card)
            if bar.value() == scroll:
                pictures[not state] = cls.picture(page, viewport, top, height)
                heights[not state] = card.height()
            card.motion.set_open(state, animate=False)
            cls.settle(card)
            if bar.value() != scroll:
                bar.setValue(scroll)
            # The repaints the round trip asked for are of the page as it was: done now, unwatched, so they
            # don't count as a change that spoils the pictures.
            draw_due()
        finally:
            PREPARED.busy = False
        if len(pictures) == 2:
            PREPARED.keep(card, area, viewport, top, pictures, heights, height)
        return True

    @staticmethod
    def settle(card):
        """Lay the card's page out to the last row now (rows shown for the first time need a pass or two)."""
        for _ in range(4):
            heights = (card.height(), card.body.height())
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            card.motion._settle()
            if (card.height(), card.body.height()) == heights:
                break

    @staticmethod
    @ends_painters
    def picture(page, viewport, top, height):
        """The page's widgets from ``top`` of the viewport down, ``height`` tall, over transparency."""
        from PySide6.QtGui import QImage
        ratio = viewport.devicePixelRatioF()
        image = QImage(QSize(viewport.width(), height) * ratio, QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        source = QRect(page.mapFrom(viewport, QPoint(0, top)), QSize(viewport.width(), height))
        QWidget.render(page, painter, QPoint(0, 0), QRegion(source), QWidget.RenderFlag.DrawChildren)
        painter.end()
        image.setDevicePixelRatio(1.0)   # drawn 1:1 in device pixels
        return image

    @property
    def running(self):
        return self.animation is not None and self.animation.state() == QAbstractAnimation.State.Running

    def turn(self, open_):
        """Put the real card in its new state (laid out once) and run the pictures toward it."""
        card = self.card
        card.motion.set_open(open_, animate=False)
        # Laid out to the last row now, once: rows shown for the first time wrap their words at their real width
        # only after a layout pass or two of their own, and the pictures must be the page as it will stay.
        PREPARED.busy = True   # its own layout's paints don't spoil other cards' pictures... nor this one's
        try:
            self.settle(card)
        finally:
            PREPARED.busy = False
        if self.bar.value() != self.scroll or card.mapTo(self.viewport, QPoint(0, 0)).y() - self.top != self.offset:
            # The page moved under the card: closing it made the page shorter than where it was scrolled to, so
            # the view had to come up. The pictures can't show that, and this used to just end: the group
            # snapped shut with no motion at all (build13, the owner: every Settings group closed badly, scrolled
            # down at 100 %). Put the card back as it was, before anything is painted, and let it fold live,
            # the way it does at 150 %: the page then comes up with it, smoothly.
            PREPARED.busy = True
            try:
                card.motion.set_open(not open_, animate=False)
                self.settle(card)
                if self.bar.value() != self.scroll:
                    self.bar.setValue(self.scroll)
                draw_due()
            finally:
                PREPARED.busy = False
            self.end()
            card.motion.set_open(open_, animate=True)
            return
        if open_ not in self.pictures:
            page = self.area.widget()
            self.heights[open_] = card.height()
            self.pictures[open_] = self.picture(page, self.viewport, self.top, self.depth)
        if self.animation is not None:
            old, self.animation = self.animation, None
            old.stop()
            old.deleteLater()
        target = 1.0 if open_ else 0.0
        self.final, self.final_rows = None, 0
        distance = abs(target - self.value)
        animation = ClockAnimation(self, big="card fold")   # it repaints the page from the card down
        from .frame_clock import clock
        reduced = clock().big_every > 1   # design: at the reduced cadence the fold is quicker, 220 / 180 ms
        opening, closing = getattr(card.body, "reveal_ms", (FOLD_OPEN_REDUCED, FOLD_CLOSE_REDUCED) if reduced
                                   else (OPEN_MS, CLOSE_MS))
        animation.setDuration(max(1, round((opening if open_ else closing) * distance)))
        animation.setStartValue(float(self.value))
        animation.setEndValue(target)
        animation.setEasingCurve(ease())
        animation.valueChanged.connect(self._step)
        animation.finished.connect(lambda: self._finished(animation))
        self.animation = animation
        self.show()
        self.raise_()
        animation.start()

    def _step(self, value):
        self.value = float(value)
        at_end = self.value == (1.0 if self.card.expanded else 0.0)
        self.draw_final(1e9 if at_end else FOLD_STRIP_MS)
        self.update()

    @ends_painters
    def draw_final(self, budget_ms):
        """Draw the end state over the backdrop, as the window will, a strip at a time for ``budget_ms``."""
        from PySide6.QtGui import QImage
        if self.final_rows >= self.height():
            return
        ratio = self.devicePixelRatioF()
        if self.final is None:
            self.final = QImage(self.size() * ratio, QImage.Format.Format_RGB32)
            self.final.setDevicePixelRatio(ratio)
            self.final_rows = 0
        started = time.perf_counter()
        page = self.area.widget()
        backdrop = backdrop_of(self.viewport)
        if backdrop.cache.isNull() or backdrop.cache.size() != backdrop.size() * ratio:
            backdrop.cache = backdrop.render_background()
        painter = QPainter(self.final)
        try:
            while self.final_rows < self.height():
                rows = min(160, self.height() - self.final_rows)
                band = QRect(0, self.final_rows, self.width(), rows)
                painter.save()
                painter.setClipRect(band)
                corner = self.mapTo(backdrop, QPoint(0, 0))
                blit_part(painter, backdrop.cache, QRect(corner, self.size()), ratio)
                painter.restore()
                source = QRect(page.mapFrom(self.viewport, QPoint(0, self.top + self.final_rows)), band.size())
                QWidget.render(page, painter, QPoint(0, self.final_rows), QRegion(source),
                               QWidget.RenderFlag.DrawChildren)
                self.final_rows += rows
                if (time.perf_counter() - started) * 1000 >= budget_ms:
                    break
        except RuntimeError:
            self.final_rows = self.height()
            self.final = None
        finally:
            painter.end()

    def _finished(self, animation):
        if animation is self.animation:
            self.end()

    def finish(self):
        self.end()

    def _moved(self, _value):
        self.end()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Hide):
            self.end()
        return False

    def end(self):
        if getattr(self, "_ended", False):
            return
        self._ended = True
        if self.animation is not None:
            old, self.animation = self.animation, None
            old.stop()
            old.deleteLater()
        try:
            self.bar.valueChanged.disconnect(self._moved)
        except (RuntimeError, TypeError):
            pass
        self.viewport.removeEventFilter(self)
        if getattr(self.card, "_shot", None) is self:
            self.card._shot = None
        self.value = 1.0 if self.card.expanded else 0.0
        self.pictures.clear()
        self.hide()
        self.deleteLater()

    def frame(self, painter):
        """This frame, in device pixels."""
        ratio = self.devicePixelRatioF()
        at_end = self.value == (1.0 if self.card.expanded else 0.0)
        if at_end and self.final is not None and self.final_rows >= self.height():
            painter.drawImage(QPoint(0, 0), self.final.copy())   # the end state, exactly as the window draws it
            return
        backdrop = backdrop_of(self.viewport)
        if backdrop is not None:
            if backdrop.cache.isNull() or backdrop.cache.size() != backdrop.size() * ratio:
                backdrop.cache = backdrop.render_background()
            corner = self.mapTo(backdrop, QPoint(0, 0))
            painter.drawPixmap(QPoint(0, 0), backdrop.cache, QRect(round(corner.x() * ratio), round(corner.y() * ratio),
                                                                   round(self.width() * ratio), round(self.height() * ratio)))
        opened, folded = self.pictures.get(True), self.pictures.get(False)
        if opened is None or folded is None:
            if self.before is not None:
                painter.drawImage(QPoint(0, 0), self.before)
            return
        high, low = self.heights[True], self.heights[False]
        reached = low + (high - low) * self.value
        device = lambda value: round(value * ratio)
        width = opened.width()
        cut = device(self.offset + reached - FOLD_EDGE)
        if cut > 0:
            painter.drawImage(QPoint(0, 0), opened, QRect(0, 0, width, cut))
        edge = device(self.offset + high - FOLD_EDGE)
        painter.drawImage(QPoint(0, cut), opened, QRect(0, edge, width, device(self.offset + high) - edge))
        below = device(self.offset + low)
        start = device(self.offset + reached)
        painter.drawImage(QPoint(0, start), folded, QRect(0, below, width, folded.height() - below))

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        ratio = self.devicePixelRatioF()
        painter.scale(1 / ratio, 1 / ratio)
        self.frame(painter)


class FoldCard(PreparesFold, QFrame):
    """Round 2's folding group: a card whose header row is a 36 px tinted icon tile, a bold title, one line
    that sums up what is inside (kept live by its page), an optional control (a click on it never folds the
    card) and a chevron. Its body holds rows with thin dividers, opening and closing with the same Reveal
    motion as every section (300 ms each way, ease-in-out, with a fade)."""

    toggled = Signal(bool)

    def __init__(self, glyph, title, summary="", rows=(), expanded=False, extra=None, head=None,
                 head_margins=(20, 16, 20, 16), body_margins=None):
        """``head``: a widget of its own in place of the icon tile, title and summary (a game's big card on
        Games, the owner 21 Dec); its ``title`` attribute, if any, is the card's title."""
        super().__init__()
        self.setObjectName("card")
        layout = Column(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = RowHeader()
        self.header.setAccessibleName(title)
        top = QHBoxLayout(self.header)
        top.setContentsMargins(*head_margins)
        top.setSpacing(14)
        self.summary = OneLine(summary, "small")   # a long summary from real data ends in "…", never widens the page
        self.summary.setObjectName("foldSummary")
        if head is None:
            self.tile = IconTile(glyph)
            top.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
            words = self.words = QVBoxLayout()   # a page may put its own line under the summary (New world's Mods)
            words.setSpacing(2)
            self.title = label(title, "row-heading", wrap=True)
            words.addWidget(self.title)
            words.addWidget(self.summary)
            show_if(self.summary, bool(summary))
            top.addLayout(words, 1)
        else:
            self.tile = None
            self.title = getattr(head, "title", None)
            self.summary.hide()
            top.addWidget(head, 1)
        self.extra = extra
        if extra is not None:
            top.addWidget(extra, 0, Qt.AlignmentFlag.AlignVCenter)
        from .popover import Chevron
        self.chevron = Chevron(16, box=18)   # turns 180° in 200 ms with the same click (build9 feedback)
        top.addWidget(self.chevron, 0, Qt.AlignmentFlag.AlignTop if head is not None else Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.header)
        self.body = QWidget()
        self.rows_layout = Column(self.body)
        # The rows' words start under the title (20 + the 36 px tile + 14, less a row's own 16 px), so the
        # tile stands alone in its column (round 2 review).
        self.rows_layout.setContentsMargins(*(body_margins or (FOLD_INSET, 0, 20, 12)))
        self.rows_layout.setSpacing(0)
        self.rows = []
        self.rows_layout.addWidget(divider())
        for row in rows:
            self.add(row)
        layout.addWidget(self.body)
        self._expanded = expanded
        self.motion = Reveal.of(self.body)
        self.motion.progress.connect(self._turn)
        self.motion.set_open(expanded, animate=False)
        self.header.setAccessibleDescription("Open" if expanded else "Closed")
        self._turn(1.0 if expanded else 0.0)
        self.chevron.set_open(expanded, animate=False)
        self.header.clicked.connect(lambda: self.set_expanded(not self._expanded))
        self.header.installEventFilter(self)

    def add(self, row):
        if self.rows and not row.property("subrow"):
            self.rows_layout.addWidget(divider())
        self.rows_layout.addWidget(row)
        self.rows.append(row)
        return row

    @property
    def expanded(self):
        return self._expanded

    def set_summary(self, text):
        if text != self.summary.text():
            self.summary.setText(text)
        self.summary.setVisible(bool(text))

    _shot = None   # FoldShot while it folds from pictures

    def set_expanded(self, expanded, animate=True):
        if expanded == self._expanded:
            return
        shot = self._shot
        if not animate and shot is not None:
            shot.end()
            shot = None
        if animate and shot is None and FOLD_SNAPSHOT:
            shot = self._shot = FoldShot.begin(self)
        if animate and shot is None:   # it folds live (125 and 150 %): never under the picture of a page sliding in
            SwapSlide.end_over(self)
        self._expanded = expanded
        self.header.setAccessibleDescription("Open" if expanded else "Closed")
        if shot is not None:
            shot.turn(expanded)
        else:
            self.motion.set_open(expanded, animate=animate)
        self.chevron.set_open(expanded, animate=animate)
        self.toggled.emit(expanded)

    def _turn(self, value):
        # The chevron turns on its own 200 ms motion (Chevron), started with the fold; this only follows it.
        self._angle = round(90 + 180 * value)


def section(title, rows, description="", badge=""):
    """Mossort's big card: a 22 px title (and a badge), a line of description, then rows with thin dividers."""
    frame, layout = card(spacing=0, margins=(26, 22, 26, 10))
    head = QHBoxLayout()
    head.setSpacing(12)
    head.addWidget(label(title, "card-title"))
    if badge:
        head.addWidget(label(badge, "chip"))
    head.addStretch(1)
    layout.addLayout(head)
    if description:
        layout.addSpacing(4)
        layout.addWidget(label(description, "muted", wrap=True))
    layout.addSpacing(10)
    for index, row in enumerate(rows):
        if index:
            layout.addWidget(divider())
        layout.addWidget(row)
    frame.rows = list(rows)
    return frame


class CheckCircle(QWidget):
    """Step marker: an empty ring, a lit ring for the current step, or a green check that can draw itself in."""

    def __init__(self, size=20, filled=False):
        super().__init__()
        self.setFixedSize(size, size)
        self.filled = filled   # done as a filled green circle with a white check (Home's checklist)
        self.done = False
        self.current = False
        self.progress = 1.0
        self.animation = None

    def set_state(self, done, current=False, animate=False):
        newly_done = done and not self.done
        self.done, self.current = done, current and not done
        self.setAccessibleName("Done" if done else ("Current step" if self.current else "Not done"))
        if newly_done and animate and not reduces_motion():
            self.animation = ClockAnimation(self)
            self.animation.setDuration(MOTION["celebrate"])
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

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = self.width()
        rect = QRectF(1, 1, side - 2, side - 2)
        if self.done:
            painter.setPen(QPen(QColor(COLORS["success"]), 1.4))
            painter.setBrush(QColor(COLORS["success"] if self.filled else "#0D1A12"))
            painter.drawEllipse(rect)
            points = [QPointF(side * x, side * y) for x, y in ((0.29, 0.52), (0.44, 0.67), (0.72, 0.37))]
            lengths = [QLineF(points[0], points[1]).length(), QLineF(points[1], points[2]).length()]
            left = sum(lengths) * self.progress
            painter.setPen(QPen(QColor("#FFFFFF" if self.filled else COLORS["success"]), max(1.6, side / 11), Qt.PenStyle.SolidLine,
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


class WarningBar(QFrame):
    """Mossort's warning bar at the top of a page: radius 12, a warning glyph, what happened, its code (to
    quote in Help or to support) and the next step as a button. It unfolds like every section (Reveal: 300 ms
    open and 300 ms close, ease-in-out, with a fade) and the content below moves with it."""

    def __init__(self, next_text, next_action, parent=None):
        super().__init__(parent)
        from .theme import MS
        self.setObjectName("problem")   # unfolds like every other section: 300 ms each way
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 12, 12)
        layout.setSpacing(12)
        mark = QLabel()
        mark.setFixedSize(20, 20)
        mark.setPixmap(icon_pixmap("Alert", "warning", 18))
        layout.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)   # level with the words and the button
        words = QVBoxLayout()
        words.setSpacing(4)
        self.text = label("", "body", wrap=True)
        words.addWidget(self.text)
        self.code = label("", "small")
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        words.addWidget(self.code)
        self.extra = QHBoxLayout()
        self.extra.setSpacing(16)
        words.addLayout(self.extra)
        layout.addLayout(words, 1)
        self.next = button(next_text, next_action, "secondary")
        layout.addWidget(self.next, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_problem(self, text, code=None):
        self.text.setText(text)
        self.code.setText(f"Code: {code}" if code else "")
        self.code.setVisible(bool(code))


class Toast(QFrame):
    """Mossort's toast, bottom right: 380 wide, radius 14, a 36 px icon tile, a 15 px SemiBold title, a line,
    and at most two buttons. It stays 6 s (a short confirmation with no line and no button: 3 s) and waits
    while the pointer is on it. It rises 8 px as it fades in (260 ms) and fades out in 200 ms."""

    closed = Signal(object)
    LIFETIME_MS = 4000   # build13 feedback: small, 4 s, then into the bell
    SHORT_MS = 4000
    WIDTH = 340
    TILE = 36
    PAD = 14      # the same on every side: the icon tile's and the close's distance from the edges
    CLOSE = 26    # the close's square
    _title_line = None

    @classmethod
    def title_line(cls):
        """The height of one line of a toast's title (the style sheet's "toast-title": 15 px, SemiBold),
        measured once: a toast is made on the UI thread and must not style a label to ask it."""
        if cls._title_line is None:
            face = QFont(QApplication.font())
            face.setPixelSize(15)
            face.setWeight(QFont.Weight.DemiBold)
            cls._title_line = QFontMetricsF(face).height()
        return cls._title_line

    def __init__(self, title, body="", tone="info", action=None, parent=None, lifetime=None, *, in_ms=None,
                 out_ms=None, tile=None, key=None, primary=None):
        super().__init__(parent)
        from .theme import Timeline, glyph_pixmap
        self.in_ms = in_ms or MOTION_SEASON["toastIn"]     # a friend request: 200 in, 140 out
        self.out_ms = out_ms or MOTION_SEASON["toastOut"]
        self.key = key   # what the toast is about (a request id): the same thing never shows twice at once
        self.setObjectName("toast")
        self.tone = tone if tone in TOAST_ICONS else "info"
        self.setProperty("tone", self.tone)
        self.title_text, self.body_text = title, body
        self.closing = False
        self.animation = None
        self.animated = not reduces_motion()
        self.timeline = Timeline(self)
        self.timeline.step.connect(self._step)
        self.timeline.finished.connect(self._settled)
        self.motion = None          # ("in" | "out", start position, end position)
        actions = [] if action is None else ([action] if isinstance(action, tuple) else list(action))[:2]
        layout = QHBoxLayout(self)
        # The close sits as far from the top and the right as the icon tile from the top and the left, and
        # the title's line is level with its middle (23 Dec, the owner: the x floated between the title and the
        # line under it, close to the right edge).
        layout.setContentsMargins(self.PAD, self.PAD, self.PAD, self.PAD)
        layout.setSpacing(12)
        name, color = TOAST_ICONS[self.tone]
        if tile is None:
            tile = QLabel()
            tile.setObjectName("toastTile")
            tile.setProperty("tone", self.tone)
            tile.setFixedSize(self.TILE, self.TILE)
            tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
            glyph = glyph_pixmap(name, COLORS.get(color, color), 18)
            tile.setPixmap(glyph if glyph is not None else icon(name, color, 18).pixmap(18, 18))
        layout.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.title = label(title, "toast-title", wrap=True)
        words.addWidget(self.title)
        self.body = label(body, "small", wrap=True)
        self.body.setVisible(bool(body))
        words.addWidget(self.body)
        self.action = None
        self.actions = []
        if actions:
            buttons = QHBoxLayout()
            buttons.setSpacing(8)
            for index, (text, callback) in enumerate(actions):
                # Mossort review: a small button, as in the bell, not a text link.
                # ``primary``: the index of an action that wears the accent fill (Accept on a friend request).
                if primary == index:
                    control = button(text, lambda checked=False, run=callback: self._act(run), "primary", "Check")
                else:
                    control = button(text, lambda checked=False, run=callback: self._act(run),
                                     "secondary" if index == 0 else "ghost")
                control.setProperty("scale", "small")
                self.actions.append(control)
                buttons.addWidget(control)
            buttons.addStretch()
            self.action = self.actions[0]
            self.callback = actions[0][1]
            words.addSpacing(4)
            words.addLayout(buttons)
        alone = not body and not actions
        if alone:
            words.insertStretch(0, 1)   # a title alone sits level with the tile, and the close with the title
        else:
            words.setContentsMargins(0, max(0, round((self.CLOSE - self.title_line()) / 2)), 0, 0)
        words.addStretch(1)   # the words stay together at the top; any spare height goes below them
        layout.addLayout(words, 1)
        self.close_button = icon_button("Close", "Dismiss notification", self.dismiss, size=self.CLOSE,
                                        icon_size=14)
        layout.addWidget(self.close_button, 0,
                         Qt.AlignmentFlag.AlignVCenter if alone else Qt.AlignmentFlag.AlignTop)
        self.setFixedWidth(self.WIDTH)
        self.setAccessibleName(f"{title}. {body}" if body else title)
        if lifetime is None:
            lifetime = self.SHORT_MS if not body and not actions else self.LIFETIME_MS
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(lifetime)
        self.timer.timeout.connect(self.dismiss)

    def _act(self, callback):
        try:
            callback()
        finally:
            self.dismiss()

    def enterEvent(self, event):
        if event is not None:
            super().enterEvent(event)
        self.timer.stop()

    def leaveEvent(self, event):
        if event is not None:
            super().leaveEvent(event)
        if not self.closing:
            self.timer.start()

    def _run(self, kind, start, end, ms):
        effect = self.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(effect)
        self.motion = (kind, start, end)
        self.animation = self.timeline
        self.timeline.play(ms)

    def _step(self, progress):
        if self.motion is None:
            return
        from .theme import MS, close_ease, part, soft_ease
        kind, start, end = self.motion
        if kind == "in":
            t = part(progress, self.in_ms, self.in_ms, soft_ease())
            opacity = t
        else:
            t = part(progress, self.out_ms, self.out_ms, close_ease())
            opacity = 1 - t
        self.move(round(start.x() + (end.x() - start.x()) * t), round(start.y() + (end.y() - start.y()) * t))
        effect = self.graphicsEffect()
        if isinstance(effect, QGraphicsOpacityEffect):
            effect.setOpacity(opacity)

    def _settled(self):
        kind = self.motion[0] if self.motion else None
        self.motion = None
        self.animation = None
        if kind == "out":
            self._finish()
        else:
            self.setGraphicsEffect(None)

    def appear(self, position):
        """Show at ``position``, rising 8 px as it fades in (at once when motion is reduced)."""
        self.show()
        self.raise_()
        self.timer.start()
        if self.animated:
            self.grab()   # style, layout and fonts ready before it moves: no slow first frame
            self._run("in", position + QPoint(0, 8), position, self.in_ms)
        else:
            self.move(position)

    def place(self, position):
        if self.motion is not None and self.motion[0] == "in":
            self.motion = ("in", self.motion[1] + (position - self.motion[2]), position)
            return
        if self.motion is None:
            self.move(position)

    def dismiss(self):
        if self.closing:
            return
        self.closing = True
        self.timer.stop()
        self.closed.emit(self)
        if self.animated and self.isVisible():
            self.timeline.stop()
            self._run("out", self.pos(), self.pos(), self.out_ms)
        else:
            self._finish()

    def _finish(self):
        self.hide()
        self.deleteLater()


class ToastHost(QObject):
    """Stacks up to two toasts in the bottom-right corner of ``area``, newest at the bottom; the same words
    twice show once (build13 feedback)."""

    MAX = 2
    MARGIN = 20
    GAP = 10

    def __init__(self, area):
        super().__init__(area)
        self.area = area
        self.toasts = []
        self.floor = 0   # the bottom of ``area`` a docked bar takes: toasts stand on top of it
        area.installEventFilter(self)

    def keep_free(self, height):
        if height != self.floor:
            self.floor = height
            self._layout()

    def show(self, title, body="", tone="info", action=None, lifetime=None, **options):
        key = options.get("key")
        if key is not None and any(item.key == key and not item.closing for item in self.toasts):
            return None   # already on screen
        if any(item.title_text == title and item.body_text == body and not item.closing for item in self.toasts):
            return None   # the same words are on screen already
        toast = Toast(title, body, tone, action, self.area, lifetime, **options)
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
        bottom = self.area.height() - self.MARGIN - self.floor
        for toast in reversed(self.toasts):
            height = toast.heightForWidth(Toast.WIDTH) if toast.hasHeightForWidth() else -1
            if height <= 0:   # the size hint measures wrapped words narrower: a gap under the title (build13)
                height = toast.sizeHint().height()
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


def stable_gutter(scroll):
    """Keep the vertical scroll bar's room on a page always (CSS "scrollbar-gutter: stable"): the bar is
    always there and simply shows no handle while there is nothing to scroll. Otherwise a section opening
    past the bottom made the bar appear, the page lost 9 px of width, every line re-wrapped and the whole
    page jumped sideways in the middle of the animation."""
    bar = scroll.verticalScrollBar()
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)

    def idle(_minimum, maximum):
        quiet = maximum <= 0
        if bar.property("idle") != quiet:
            bar.setProperty("idle", quiet)
            repolish(bar)

    bar.rangeChanged.connect(idle)
    idle(bar.minimum(), bar.maximum())
    return scroll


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

    @ends_painters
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


SEVERE_WORDS = ("Delete", "Remove", "End", "Forget", "Unlink", "Erase", "Uninstall")


# The picture by a dialog's title, by the words it starts with; one a caller names comes first.
DIALOG_PICTURES = (
    ("Backups of", "history"), ("Save copies", "Save"), ("Send save", "Save"), ("Server password", "Lock"),
    ("Join with a code", "Key"), ("Rename", "edit"), ("Mods", "Puzzle"), ("Server log", "Document"),
    ("Shutting down", "power"), ("Report", "bug"), ("Leave", "SignOut"), ("Leaving", "SignOut"),
    ("Start a crew", "Friends"), ("Your crew", "Friends"), ("Update", "Download"), ("Server files", "Download"),
    ("Joining", "Play"), ("Starting", "Play"), ("Stop your world", "power"), ("Connect needs", "power"),
    ("Go back to", "history"), ("Clear", "Trash"), ("Discard", "Trash"), ("Keep these lines", "Save"), ("Roll back", "history"),
    ("Cancel this start", "Stop"), ("Cancel starting", "Stop"), ("Start again", "Play"), ("Stop ", "power"),
    ("Your copy", "history"), ("Continue ", "history"), ("The last save", "Save"), ("This world’s", "Folder"),
    ("Change the password", "Lock"), ("Sharever Network needs", "Shield"), ("Windows", "Shield"), ("Couldn’t", "Alert"),
    ("Reset", "Refresh"), ("Unfollow", "Friends"), ("Block", "Shield"), ("Kick", "SignOut"), ("Ban", "Shield"),
)

SMALL, MEDIUM, LARGE = 460, 560, 760   # px: the three widths a dialog has. Bigger ones are workplaces of their own.


def dialog_width(needed, most):
    """The first of the three widths that holds ``needed``; past the largest, and past ``most``, just what fits."""
    return next((wide for wide in (SMALL, MEDIUM, LARGE) if wide >= needed), needed) if needed <= LARGE else min(needed, most)


def dialog_picture(title):
    return next((picture for start, picture in DIALOG_PICTURES if title.startswith(start)), None)


class Dialog(QDialog):
    """Every popup's one look (0.5.6): a near-black card over the window, which dims to 50 % black. At its top a picture
    (an icon, or the world's map: show_picture), beside it a short bold title with its line, and the × that always closes
    it. The buttons are bottom right, always in one order: the way back, what else there is, and last the one filled
    button, the thing to do. It has one of three widths and is exactly as tall as its content. The safe choice is the
    default button (Enter): Cancel when the action is destructive."""

    WIDTH = SMALL
    DIMS = True     # False: the window behind stays bright and usable (OpenArkDialog)
    CLOSES = True   # False: no × (its only button already is the way out)

    BAND = 40       # px: a line that comes and goes leaves the buttons where they are, a part that went closes up
    growing = False
    wide = tall = 0  # the size its content was given (fit), 0 before the first time
    least = 0        # the width what can't wrap asked for then

    def laid_out(self):
        """Other words came while it is open: it gets the room they need, instead of cutting them, and doesn't keep the
        room of what went."""
        if self.growing or not self.isVisible() or self.layout() is None:
            return
        self.growing = True
        try:
            self.room_for_buttons()
            layout = self.layout()
            needed = max(self._needed(layout, self.width()), self.minimumHeight())
            if needed > self.height() or self.wide and layout.totalMinimumSize().width() > self.least \
                    or needed < self.tall - self.BAND:
                self.fit()
        finally:
            self.growing = False

    def __init__(self, parent, title, detail="", *, confirm="OK", cancel="Cancel", destructive=False,
                 header_icon=None, close_x=False, why=""):
        """``header_icon``: an icon name for the tile by the title, else the title's own (DIALOG_PICTURES). ``close_x``
        with no ``cancel``: there are no buttons below at all (Add a friend). ``detail`` is for what has to be known
        before a press (what is lost, what went wrong); what only explains goes in ``why``, a "?" after the title."""
        super().__init__(parent)
        from .theme import Tween
        self.frame_gate = FrameGate(self)
        self.setWindowTitle("Sharever Connect")
        self.setObjectName("sheet")
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumWidth(self.WIDTH)
        self.arrival = Tween(self, 1.0, "dialog")
        self.arrival.changed.connect(self._arrive)
        self.scrim = None
        self.target = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 22, 22, 20)
        layout.setSpacing(14)
        self.heading = heading = hinted(title, why, "dialog-title") if why else label(title, "dialog-title", wrap=True)
        # A truly destructive confirm (delete, remove, end without saving) wears a warning tile by its title
        # and the dark red fill; one that only stops something (Save and stop) stays crimson (Mossort review).
        self.severe = destructive and (confirm or "").split(" ")[0] in SEVERE_WORDS
        self.close_x = None
        header_icon = header_icon or dialog_picture(title)
        self.header = top = QHBoxLayout()
        top.setSpacing(14)
        self.tile = tile = QLabel()
        tile.setObjectName("toastTile")
        tile.setFixedSize(44, 44)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self.severe:
            tile.setProperty("tone", "error")
            tile.setPixmap(icon_pixmap("Trash" if confirm.startswith(("Delete", "Remove")) else "Alert", "error", 20))
        elif destructive or header_icon == "Alert":
            tile.setProperty("tone", "warning")
            tile.setPixmap(icon_pixmap(header_icon or "Alert", "warning", 20))
        else:
            tile.setPixmap(icon_pixmap(header_icon or "Info", "accentHighlight", 20))
        top.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
        # The title alone stands level with the picture's middle, with its line under it both do. The × is level with
        # the title in either (the owner, 23 Dec), its room above and below the words is the gap to the line.
        words, self.title_row = QVBoxLayout(), QHBoxLayout()
        closes = close_x or self.CLOSES
        words.setSpacing(0 if closes else 4)
        self.title_row.setSpacing(14)
        self.title_row.addWidget(heading, 1)
        words.addStretch(1)
        words.addLayout(self.title_row)
        self.detail = label(detail, "muted", wrap=True)
        show_if(self.detail, bool(detail))
        words.addWidget(self.detail)
        words.addStretch(1)
        top.addLayout(words, 1)
        if closes:
            self.close_x = icon_button("Close", "Close", size=32, icon_size=16, tip="Close")
            self.close_x.setAutoDefault(False)
            self.close_x.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.close_x.clicked.connect(self.reject)
            self.title_row.addWidget(self.close_x, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        layout.addLayout(self.body, 1)   # a window taller than its content gives the rest to it, never to the title
        self.actions = actions = QHBoxLayout()
        actions.addStretch()
        self.cancel_button = None
        if cancel:
            self.cancel_button = button(cancel, self.reject)
            actions.addWidget(self.cancel_button)
        # Red is for the one thing to do; a window with nothing to do closes with a quiet button.
        quiet = cancel is None and confirm in ("Close", "Done", "OK")
        self.confirm_button = button(confirm, self.accept, "danger" if self.severe else "secondary" if quiet else "primary")
        for control in (self.cancel_button, self.confirm_button):
            if control is not None:
                control.setProperty("scale", "large")   # Mossort: a dialog's buttons are the big size (40)
        self.confirm_button.setDefault(not destructive)
        if destructive and self.cancel_button is not None:
            self.cancel_button.setDefault(True)
            self.cancel_button.setAutoDefault(True)
        actions.addWidget(self.confirm_button)
        if close_x and cancel is None:
            self.confirm_button.hide()   # the header's × closes: no Close button below
            self.confirm_button.setDefault(False)
            self.confirm_button.setParent(self)
            self.footer = None
        else:
            layout.addSpacing(4)
            layout.addLayout(actions)
            self.footer = actions

    MAX_WIDTH = LARGE
    BUTTON = 88     # px: the narrowest button in the bottom row
    answer = None

    def keep_in_sight(self, widget):
        """``widget`` says why a press did nothing: right above the buttons, never scrolled away with the rest."""
        self.answer = widget
        self.layout().insertWidget(self._content_end(), widget)

    def _content_end(self):
        """How many of the outer layout's items are the dialog's content: the answer line, the space above the
        buttons and the buttons come after."""
        outer = self.layout()
        for index in range(outer.count()):
            if self.answer is not None and widget_at(outer, index) is self.answer:
                return index
            if self.footer is not None and layout_at(outer, index) is self.footer:
                return index - 1 if index > 0 and space_at(outer, index - 1) else index
        return outer.count()

    @ends_painters
    def paintEvent(self, event):
        from .theme import color
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color("dialogBorder"), 1))
        painter.setBrush(color("dialog"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)
        if self.cut_below():   # a fine line above the buttons while there is more under it (as the mod sheet's)
            painter.fillRect(QRect(1, self.scroller.geometry().bottom() + 1, self.width() - 2, 1),
                             QColor(COLORS["hover"]))

    def cut_below(self):
        """True while the content scrolls, there are buttons under it, and its end isn't in view."""
        if self.scroller is None or self.footer is None:
            return False
        bar = self.scroller.verticalScrollBar()
        return bar.value() < bar.maximum()

    def host(self):
        parent = self.parentWidget()
        host = parent.window() if parent is not None else None
        return host if host is not None and host.isVisible() and host is not self else None

    def show_picture(self, picture):
        """``picture`` stands in the icon's place (a world's map: views.world_dialog); None keeps the icon."""
        if picture is not None:
            self.header.replaceWidget(self.tile, picture)
            self.header.setAlignment(picture, Qt.AlignmentFlag.AlignTop)
            self.tile.hide()
            self.tile.deleteLater()
            self.tile = picture
        return self

    def order_buttons(self):
        """The way back first, the filled button last, whatever a caller added and in which order. What stands left of
        the empty space (More options, Discord) stays there. A lone Close goes: the × is the same."""
        row, found, after = self.actions, [], False
        for index in range(row.count()):
            control = widget_at(row, index)
            after = after or control is None
            if after and isinstance(control, QPushButton):
                found.append(control)

        def place(control):
            if control is self.cancel_button:
                return 0
            if control.property("kind") in ("primary", "danger"):
                return 3 if control.property("kind") == "danger" and len(found) < 3 else 2
            return 0 if control is self.confirm_button and self.cancel_button is None else 1

        wanted = sorted(found, key=place)
        if wanted != found:
            for control in found:
                row.removeWidget(control)
            for control in wanted:
                row.addWidget(control)
        self.room_for_buttons()
        if self.close_x is not None and self.cancel_button is None and self.confirm_button.text() == "Close" \
                and self.footer is not None:
            alone = not any(not item.isHidden() for item in found if item is not self.confirm_button)
            self.confirm_button.setVisible(not alone)
            self.close_x.setDefault(alone)

    def room_for_buttons(self):
        """Every button in the bottom row is at least 88 px wide and never narrower than its words. A minimum of its
        own takes the place of the one Qt reads from the words, so only a button with short words gets it."""
        for index in range(self.actions.count()):
            control = widget_at(self.actions, index)
            if isinstance(control, QPushButton) and control.minimumWidth() in (0, self.BUTTON):
                least = 0 if control.sizeHint().width() >= self.BUTTON else self.BUTTON
                if control.minimumWidth() != least:
                    control.setMinimumWidth(least)

    def big_buttons(self):
        """Every button in the bottom row is the big size (40), the ones a caller added too, so the row stays
        one line (Mossort review)."""
        for index in range(self.actions.count()):
            control = widget_at(self.actions, index)
            if isinstance(control, QPushButton) and control.property("scale") != "large":
                control.setProperty("scale", "large")
                control.style().unpolish(control)
                control.style().polish(control)

    def showEvent(self, event):
        self.big_buttons()
        self.order_buttons()
        super().showEvent(event)
        self.fit()
        host = self.host()
        if host is not None:
            centre = host.mapToGlobal(host.rect().center())
            self.target = QPoint(centre.x() - self.width() // 2, centre.y() - self.height() // 2)
            QTimer.singleShot(0, self, self._dim)   # a picture of the whole window: not in the press (4K, 25 Dec)
        else:
            self.target = self.pos()
        self.arrival.stop()
        self.arrival.value = self.arrival.target = 0.0
        self._arrive(0.0)
        self.arrival.to(1.0)

    def _dim(self):
        """The window behind the dialog goes darker, unless the dialog is gone again already."""
        host = self.host()
        if self.scrim is None and self.DIMS and host is not None and self.isVisible():
            from .theme import Scrim
            self.scrim = Scrim(host)

    def _arrive(self, t):
        if self.target is not None:
            self.move(self.target.x(), self.target.y() + round(6 * (1 - t)))
        self.setWindowOpacity(t)

    def done(self, result):
        self.arrival.finish()
        if self.scrim is not None:
            self.scrim.leave()
            self.scrim = None
        super().done(result)

    def hideEvent(self, event):
        if self.scrim is not None:
            self.scrim.leave()
            self.scrim = None
        super().hideEvent(event)

    scroller = None
    SCROLL_ROOM = 12   # px between the content and its scroll bar, only while it scrolls

    def flush_layouts(self):
        """Run the layout requests posted to this dialog and its children now, deepest first (a box's request
        posts its parent's, which then runs in the same pass). Nothing outside the dialog is laid out."""
        lay_out_inside(self)

    def fit(self):
        """As wide as the words need up to MAX_WIDTH, exactly as tall as the content at that width (no empty
        band under the buttons), and never taller than 90% of the screen. Content taller than that scrolls,
        with the buttons kept in view below it (build20: on a 1366x768 screen at 150 % a dialog squeezed its
        words until they were cut)."""
        # Words changed just now (a picked world's line wrapping to two) are in their own box's layout only until
        # its posted layout request runs: measured before that, the dialog kept its old height and squeezed its
        # rows (22 Dec, shot 20: the world rows at 34 px, "Ragnarok Trio" cut at the bottom).
        # The flush runs those requests; activating again clears the nested layouts' kept heights (invalidate
        # alone clears only the outer one's). Only the dialog's own widgets: a flush of the whole app's requests
        # laid out every page behind it too, on each fit (one per keystroke in some dialogs).
        self.flush_layouts()
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        room = self.room(screen)
        layout = self.layout()
        layout.invalidate()
        layout.activate()
        # Words wrap, so they never ask for a wider window: what can't wrap does, the buttons above all. It never gets
        # narrower while it is open; the size Qt opened it with says nothing (it depends on the screen).
        self.least = layout.totalMinimumSize().width()
        needed = max(self.least, self.minimumWidth(), self.wide)
        width = max(self.minimumWidth(), min(dialog_width(needed, self.MAX_WIDTH), int(screen.width() * 0.9)))
        self.wide = width
        if self.scroller is None:
            height = self._needed(layout, width)
            if height <= room:
                self.tall = height
                self.resize(width, height)
                return
            self._scroll_content()
        self.tall = 0   # scrolling, it has its height from the screen
        # Everything but the content (margins, the buttons), then the content in what is left.
        self.scroller.setFixedHeight(0)
        layout.invalidate()
        rest = self._needed(layout, width)
        margins = layout.contentsMargins()
        inside = width - margins.left() - margins.right()
        content = self.scroller.widget().layout()
        content.setContentsMargins(0, 0, 0, 0)
        wanted = self._needed(content, inside)
        if wanted > room - rest:   # it scrolls: the bar and the room beside it take their width from the words
            content.setContentsMargins(0, 0, self.SCROLL_ROOM, 0)
            wanted = self._needed(content, inside - self.scroller.verticalScrollBar().sizeHint().width())
        else:   # a bar still there from before would keep its width, and so itself
            self.scroller.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        shown = max(0, min(wanted, room - rest))
        self.scroller.setFixedHeight(shown)
        layout.activate()   # the dialog's minimum height follows: it still held the whole content's
        over = max(rest + shown, self.minimumHeight()) - room
        if over > 0:   # the layout's own spacing around the area, measured only now
            shown = max(0, shown - over)
            content.setContentsMargins(0, 0, self.SCROLL_ROOM, 0)   # it scrolls now, if it didn't before
            self.scroller.setFixedHeight(shown)
            layout.activate()
        self.resize(width, max(rest + shown, self.minimumHeight()))
        self.scroller.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def room(self, screen):
        """The tallest it may be on ``screen`` (its available area)."""
        return int(screen.height() * 0.9)

    @staticmethod
    def _needed(layout, width):
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.totalSizeHint().height()
        return max(height, layout.totalMinimumSize().height())

    def _scroll_content(self):
        """Move the title, words and body into a scroll area above the buttons (once, when they don't fit)."""
        outer = self.layout()
        end = self._content_end()
        content = QWidget()
        content.setObjectName("dialogContent")
        inner = QVBoxLayout(content)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(outer.spacing())
        for _ in range(end):
            stretch = outer.stretch(0)
            item = outer.takeAt(0)
            if item.widget() is not None:
                inner.addWidget(item.widget(), stretch, item.alignment())
            elif item.layout() is not None:
                inner.addLayout(item.layout(), stretch)
            elif item.spacerItem() is not None:
                spacer = item.spacerItem()
                if spacer.expandingDirections() & Qt.Orientation.Vertical:
                    inner.addStretch(stretch)
                else:
                    inner.addSpacing(spacer.sizeHint().height())
        scroller = QScrollArea()
        scroller.setObjectName("dialogScroll")
        scroller.setFrameShape(QFrame.Shape.NoFrame)
        scroller.setWidgetResizable(True)
        scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroller.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # The dialog's own colour behind the words, not the page's darker one (as mods_dialogs' lists do it)
        content.setStyleSheet("QWidget#dialogContent { background: transparent; }")
        scroller.viewport().setStyleSheet("QWidget#qt_scrollarea_viewport { background: transparent; }")
        scroller.setWidget(content)
        outer.insertWidget(0, scroller)
        scroller.show()   # not "hidden" to the layout while it measures (Qt would show it only later)
        self.scroller = scroller
        for moved in (scroller.verticalScrollBar().valueChanged, scroller.verticalScrollBar().rangeChanged):
            moved.connect(lambda *_: self.update())   # the line above the buttons comes and goes


def confirm(parent, title, detail, action, *, destructive=False, cancel="Cancel", recommend=None, picture=None):
    """True for ``action``. ``recommend`` (words, chosen): a better way out, as the main button in ``action``'s place
    (which turns quiet); pressing it calls ``chosen()`` and the answer is False. ``picture``: Dialog.show_picture."""
    ask = Dialog(parent, title, detail, confirm=action, cancel=cancel, destructive=destructive).show_picture(picture)
    if recommend is not None:
        words, chosen = recommend
        better = button(words, lambda: (chosen(), ask.reject()), "primary")
        ask.confirm_button.setProperty("kind", "secondary")
        ask.confirm_button.setDefault(False)
        ask.confirm_button.setAutoDefault(False)
        ask.actions.addWidget(better)
        better.setDefault(True)
    return ask.exec() == QDialog.DialogCode.Accepted


def dialog(parent, title, detail, *, warning=False):
    """A message with one OK, styled like every other dialog (redesign phase 5). Before the theme is applied
    (Connect can't start, or is already running) it falls back to Windows' own message box."""
    app = QApplication.instance()
    if app is not None and app.styleSheet():
        note = Dialog(parent, title, detail, confirm="OK", cancel=None)
        note.setAccessibleDescription("Warning" if warning else "")
        note.exec()
        return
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


class Spinner(QWidget):
    """A 14 px turning arc inside a busy button. One shared timer turns every spinner on screen; each repaints
    only its own 14 px."""

    _all = []
    _timer = None
    angle = 0

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(14, 14)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        Spinner._all.append(self)
        self.destroyed.connect(lambda *_: None)
        if Spinner._timer is None:
            Spinner._timer = QTimer()
            Spinner._timer.setInterval(33)
            Spinner._timer.timeout.connect(Spinner._turn)
        if not reduces_motion():
            Spinner._timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        if Spinner._timer is not None and not Spinner._timer.isActive() and not reduces_motion():
            Spinner._timer.start()

    @staticmethod
    def _turn():
        Spinner.angle = (Spinner.angle + 24) % 360
        alive, shown = [], False
        for spinner in Spinner._all:
            if shiboken6.isValid(spinner):
                alive.append(spinner)
                if spinner.isVisible():
                    spinner.update()
                    shown = True
        Spinner._all = alive
        # Polish (idle CPU): with no spinner on screen the timer rests; showing one starts it again. It used to
        # tick 30 times a second as long as any spinner existed, hidden ones included.
        if not shown and Spinner._timer is not None:
            Spinner._timer.stop()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(255, 255, 255, 60), 2)
        painter.setPen(pen)
        box = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        painter.drawEllipse(box)
        pen.setColor(QColor("#FFFFFF"))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(box, -Spinner.angle * 16, 100 * 16)


def is_busy_text(text):
    """A button whose words say it is working ("Starting…", "Saving…"): it shows a spinner in place of its icon.
    A button that opens something ("Change…", "All backups…", "Stop starting…") is not busy: only words that
    start with an -ing word are."""
    if not text or not text.endswith("…") or not text[:1].isupper():
        return False
    return text.split()[0].rstrip("…").endswith("ing")


def update_busy(control):
    """Show or remove ``control``'s spinner to match its words: pressed, then busy inside the button."""
    busy = is_busy_text(control.text())
    spinner = getattr(control, "_spinner", None)
    if spinner is not None and not shiboken6.isValid(spinner):
        spinner = control._spinner = None
    if busy == (spinner is not None):
        if spinner is not None:
            _place_spinner(control)
        return
    if busy:
        control._spinner = Spinner(control)
        if not isinstance(control, SoftButton):
            control._resting_icon = control.icon()
            blank = QPixmap(control.iconSize() * 2)
            blank.fill(Qt.GlobalColor.transparent)
            control.setIcon(QIcon(blank))   # keeps the icon's room, so the words don't move
        control.setProperty("busy", True)
        _place_spinner(control)
        control._spinner.show()
        control.update()
    else:
        spinner.hide()
        spinner.deleteLater()
        control._spinner = None
        if not isinstance(control, SoftButton) and hasattr(control, "_resting_icon"):
            control.setIcon(control._resting_icon)
        control.setProperty("busy", False)
        control.update()


def _place_spinner(control):
    from PySide6.QtWidgets import QStyle, QStyleOptionButton
    spinner = control._spinner
    metrics = QFontMetricsF(control.font())
    words = metrics.horizontalAdvance(control.text())
    room = control.iconSize().width() if not isinstance(control, SoftButton) else getattr(control, "icon_size", 14)
    if isinstance(control, SoftButton):
        from .theme import font as theme_font
        words = QFontMetricsF(theme_font(control.role, control.font())).horizontalAdvance(control.text())
        room = control.icon_size + (8 if control.text() else 0)
        left = (control.width() - words - room) / 2
    else:
        option = QStyleOptionButton()
        option.initFrom(control)
        area = control.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, control)
        left = area.center().x() - (words + room) / 2
        if control.property("kind") in ("ghost", "nav", "link", "quiet-danger", "disclosure"):
            left = area.left()
    spinner.move(round(max(2, left)), round((control.height() - spinner.height()) / 2))


class HoverGuard(QObject):
    """Keeps buttons from looking hovered after the pointer has gone.

    Qt only clears a widget's hover state on a Leave event. A button that is hidden, covered by a
    dialog or menu, or moved out from under the pointer (a page switch, a collapsing section) gets
    none, and keeps its hover color until something else is clicked. When a button is hidden or a
    window becomes active again, its hover state is set from where the pointer really is."""

    def eventFilter(self, watched, event):
        kind = event.type()
        if (kind == QEvent.Type.Polish and isinstance(watched, QWidget)
                and (not watched.isWindow() or isinstance(watched, QAbstractButton))
                and watched.focusPolicy() != Qt.FocusPolicy.NoFocus and not takes_focus(watched)):
            # Connect is used with the mouse (the owner, build11): only text fields take the focus, so Tab
            # moves between a form's fields and nothing else, and no button, link, card or menu row ever
            # shows a keyboard highlight. Typing, Enter (a dialog's default button), Esc and Ctrl+K still work.
            watched.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if kind == QEvent.Type.Show and isinstance(watched, QAbstractButton) and (
                is_busy_text(watched.text()) or getattr(watched, "_spinner", None) is not None):
            update_busy(watched)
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


TEXT_INPUTS = (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)


def takes_focus(widget):
    """Only text fields take the keyboard focus (and an editable select, whose field is one)."""
    return isinstance(widget, TEXT_INPUTS) or (isinstance(widget, QComboBox) and widget.isEditable())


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
    from .app_guard import app_guard
    shared = app_guard(app)
    if shared.part("hover") is None:
        shared.add("hover", HoverGuard(app))
    families = load_fonts()
    family = FONT_FAMILY if FONT_FAMILY in families else "Segoe UI"
    mono = MONO_FAMILY if MONO_FAMILY in families else "Consolas"
    app.setStyle("Fusion")
    font = QFont(family)
    font.setFamilies(ui_families(families | {family}))   # emoji and symbols never show as boxes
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
    # the sizes are the box with its 1 px border
    icon_boxes = " ".join(
        f'QPushButton[iconBox="{width}x{height}"] {{ padding: 0; min-width: {width - 2}px; max-width: {width - 2}px; '
        f'min-height: {height - 2}px; max-height: {height - 2}px; }}' for width, height in ICON_BOXES)
    app.setStyleSheet(f"""
      QMainWindow, QDialog, QMessageBox {{ background: {c['canvas']}; }}
      QDialog {{ background: {c['elevated']}; }}
      QDialog#sheet {{ background: transparent; }}
      QLabel {{ color: {c['text']}; background: transparent; }}
      QLabel[role="title"] {{ font-size: 40px; font-weight: 700; letter-spacing: -0.5px; }}
      QLabel#diagnosticsHeadline {{ font-size: 24px; font-weight: 700; letter-spacing: -0.2px; }}
      QLabel[role="hero-title"] {{ font-size: 34px; font-weight: 700; letter-spacing: -0.4px; }}
      QLabel[role="page-subtitle"] {{ color: {c['secondary']}; font-size: 16px; }}
      QLabel[role="world-title"] {{ font-size: 26px; font-weight: 700; letter-spacing: -0.3px; }}
      QLabel[role="card-title"] {{ font-size: 18px; font-weight: 700; }}
      QLabel[role="bar-title"] {{ font-size: 16px; font-weight: 600; }}
      QLabel[role="step-number"] {{ background: {c['accent']}; color: #FFFFFF; border-radius: 13px; font-size: 13px;
                                    font-weight: 700; }}
      QLabel[role="row-heading"][done="true"] {{ color: {c['secondary']}; }}
      QLabel[role="row-heading"] {{ font-size: 16px; font-weight: 600; }}
      QLabel[role="menu-title"] {{ font-size: 15px; font-weight: 700; }}
      QLabel[role="account-title"] {{ font-size: 14px; font-weight: 600; }}
      QLabel[role="account-detail"] {{ color: {c['secondary']}; font-size: 14px; }}
      QLabel[role="edition"] {{ color: #FF5A5F; font-size: 14px; font-weight: 600; }}
      QLabel[role="edition-title"] {{ font-size: 14px; font-weight: 700; }}
      QLabel[role="search"] {{ color: {c['secondary']}; font-size: 14px; }}
      QLabel[role="keys"] {{ color: {c['muted']}; font-size: 12px; font-weight: 500; }}
      QLabel#iconTile {{ background: rgba(229, 32, 46, 0.16); border: 0; border-radius: 10px; }}
      QLabel#iconTile[big="true"] {{ border-radius: 14px; }}
      QLabel#iconTile[tone="success"] {{ background: rgba(74, 222, 128, 0.12); }}
      QLabel#iconTile[tone="warning"] {{ background: rgba(251, 191, 36, 0.12); }}
      QLabel#iconTile[tone="error"] {{ background: rgba(248, 113, 113, 0.12); }}
      QLabel#tourStop {{ background: {c['border']}; border: 0; border-radius: 7px; }}
      QLabel#tourStop[lit="true"] {{ background: rgba(229, 32, 46, 0.16); }}
      QLabel[role="support-title"] {{ font-size: 17px; font-weight: 600; }}
      QPushButton#pictureEdit {{ background: rgba(20, 12, 13, 0.86); border: 1px solid {c['border']};
        border-radius: 11px; padding: 0; min-height: 0; }}
      QPushButton#pictureEdit:hover {{ background: {c['accent']}; }}
      QFrame#popover {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 16px; }}
      QLabel[role="guide-tag"] {{ color: #FF5A5F; font-size: 12px; font-weight: 600; background: rgba(229, 32, 46, 0.14);
        border-radius: 10px; padding: 2px 9px; }}
      QLabel[role="support-hero"] {{ font-size: 36px; font-weight: 700; letter-spacing: -0.4px; }}
      QFrame#rowHeader {{ background: transparent; border: 0; border-radius: 14px; }}
      QWidget#topbar {{ background: transparent; border: 0; }}
      QLabel#logoTile {{ background: transparent; }}
      QLabel[role="hero"] {{ font-size: 26px; font-weight: 600; }}
      QLabel[role="dialog-title"] {{ font-size: 16px; font-weight: 600; }}
      QLabel[role="section"] {{ font-size: 18px; font-weight: 700; }}
      QLabel[role="row-title"] {{ font-size: 15px; font-weight: 600; }}
      QLabel[role="panel-title"] {{ font-size: 18px; font-weight: 700; }}
      QLabel[role="value"] {{ font-size: 18px; font-weight: 500; }}
      QLabel[role="muted"] {{ color: {c['secondary']}; font-size: 14px; }}
      QLabel[role="small"] {{ color: {c['subtle']}; font-size: 12px; }}
      QLabel[role="link-words"] {{ color: {c['secondary']}; font-size: 13px; font-weight: 500; }}
      QLabel[role="link-words"][lit="true"] {{ color: {c['text']}; }}
      QLabel[role="caption"] {{ color: {c['subtle']}; font-size: 12px; }}
      QLabel[link="true"]:hover {{ color: {c['text']}; }}
      QLabel[role="group"] {{ color: {c['secondary']}; font-size: 12px; font-weight: 500; }}
      QLabel[role="mono"] {{ font-family: "{mono}"; font-size: 12px; color: {c['text']}; }}
      QLabel[role="code"] {{ font-family: "{mono}"; font-size: 34px; font-weight: 500; letter-spacing: 4px; }}
      QLabel[role="wordmark"] {{ font-size: 28px; font-weight: 700; letter-spacing: -0.56px; }}
      QLabel[role="badge"] {{ color: {c['secondary']}; font-size: 10px; font-weight: 500;
        border: 1px solid {c['border']}; border-radius: 6px; padding: 1px 6px; }}
      QLabel[role="tag"] {{ color: {c['secondary']}; font-size: 12px; font-weight: 500;
        background: rgba(255, 255, 255, 0.06); border: 0; border-radius: 10px; padding: 2px 8px; }}
      QLabel[role="error"] {{ color: {c['error']}; }}
      QLabel[role="success-small"] {{ color: {c['success']}; font-size: 12px; }}
      QLabel[role="caps"] {{ color: {c['secondary']}; font-size: 12px; font-weight: 700; letter-spacing: 1.2px; }}
      QLabel[role="person"] {{ font-size: 16px; font-weight: 600; }}
      QLabel[role="person-line"] {{ color: {c['secondary']}; font-size: 13px; }}
      QLabel[role="person-line"][live="true"] {{ color: {c['success']}; }}
      QLabel[role="crew-tag"] {{ color: {c['accentHighlight']}; background: rgba(209, 31, 46, 0.16); border: 0;
        border-radius: 8px; padding: 1px 7px; font-size: 12px; font-weight: 600; }}
      QLabel[role="field-error"] {{ color: {c['error']}; font-size: 13px; }}
      QLabel[role="menu-caption"] {{ color: rgba(255, 255, 255, 0.60); font-size: 13px; }}
      QLabel#menuRowText:disabled {{ color: rgba(255, 255, 255, 0.38); }}
      QLabel#menuRowRight {{ color: rgba(255, 255, 255, 0.50); font-size: 13px; }}
      QLabel#menuRowDetail {{ color: rgba(255, 255, 255, 0.55); font-size: 12px; }}
      QLabel#menuBadge {{ color: #FFFFFF; background: #C81723; border-radius: 9px; padding: 0 6px;
        min-width: 6px; min-height: 18px; max-height: 18px; font-size: 12px; font-weight: 600; }}
      QLabel[role="warning-small"] {{ color: {c['warning']}; font-size: 12px; }}
      QLabel[role="pill"] {{ font-size: 12px; font-weight: 500; }}
      QLabel[role="pill"][tone="success"] {{ color: {c['success']}; }}
      QLabel[role="pill"][tone="warning"] {{ color: {c['warning']}; }}
      QLabel[role="pill"][tone="error"] {{ color: {c['error']}; }}
      QLabel[role="pill"][tone="neutral"] {{ color: {c['secondary']}; }}
      QLabel[role="pill"][tone="accent"] {{ color: {c['accentHighlight']}; }}
      QFrame#pill {{ border: 1px solid transparent; background: transparent; }}
      QFrame#pill[card="true"] QLabel[role="pill"] {{ font-size: 13px; font-weight: 600; }}
      QLabel[role="pill"][big="true"] {{ font-size: 15px; color: {c['text']}; }}
      QWidget#sidebar {{ background: transparent; }}
      QFrame#card {{ background: #171415; border: 1px solid rgba(255, 255, 255, 0.09); border-radius: 16px; }}
      QFrame#card[hover="true"] {{ background: {c['surface']}; }}
      QFrame#headerActions {{ background: transparent; border: none; }}
      QFrame#runningBar {{ background: #171415; border: 1px solid rgba(255, 255, 255, 0.09); border-radius: 14px; }}
      QFrame#step {{ background: #1F1A1B; border: none; border-radius: 12px; }}
      QPushButton#captionButton, QPushButton#captionClose {{ background: transparent; border: 0; border-radius: 0;
        padding: 0; min-height: 48px; max-height: 48px; min-width: 46px; max-width: 46px; color: {c['text']};
        font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets"; font-size: 10px; font-weight: 400; }}
      QPushButton#captionButton:hover, QPushButton#captionButton[ncHover="true"] {{
        background: rgba(255, 255, 255, 0.13); }}
      QPushButton#captionButton:pressed {{ background: rgba(255, 255, 255, 0.08); }}
      QPushButton#captionClose:hover, QPushButton#captionClose[ncHover="true"] {{ background: #C42B1C;
        color: #FFFFFF; }}
      QPushButton#captionClose:pressed {{ background: #B3202F; color: #FFFFFF; }}
      QLabel[role="fact-label"] {{ color: {c['secondary']}; font-size: 15px; }}
      QLabel[role="fact-value"] {{ color: {c['text']}; font-size: 15px; }}
      QWidget#worldLine {{ background: transparent; border-left: 2px solid transparent; }}
      QWidget#worldLine[selected="true"] {{ background: rgba(229, 32, 46, 0.08); border-left: 2px solid {c['accent']}; }}
      QLabel#hint {{ color: {c['secondary']}; font-size: 10px; font-weight: 600; border: 1px solid {c['border']};
        border-radius: 8px; background: {c['elevated']}; }}
      QLabel#hint:hover {{ color: {c['text']}; }}
      QPushButton#account {{ background: transparent; border: 1px solid transparent; border-radius: 10px;
        padding: 0; text-align: left; }}
      QPushButton#account:hover {{ background: rgba(255, 255, 255, 0.06); }}
      QFrame#hero {{ background: #171415; border: 1px solid rgba(255, 255, 255, 0.09); border-radius: 16px; }}
      QFrame#hero QLabel[role="page-subtitle"], QFrame#hero QLabel[role="muted"] {{ color: rgba(255, 255, 255, 0.9); }}
      QFrame#notice {{ background: #1A150A; border: 1px solid #5A4614; border-radius: 12px; }}
      QFrame#problem {{ background: rgba(251, 191, 36, 0.07); border: 1px solid rgba(251, 191, 36, 0.35);
        border-radius: 12px; }}
      QFrame#divider {{ background: {c['hover']}; border: 0; }}
      QWidget#sidebar QFrame#divider {{ background: rgba(255, 255, 255, 0.20); }}
      QFrame#toast {{ background: #141416; border: 1px solid rgba(255, 255, 255, 0.09); border-radius: 14px; }}
      QLabel#toastTile {{ background: rgba(229, 32, 46, 0.16); border-radius: 10px; }}
      QLabel#toastTile[tone="success"] {{ background: rgba(74, 222, 128, 0.12); }}
      QLabel#toastTile[tone="warning"] {{ background: rgba(251, 191, 36, 0.12); }}
      QLabel#toastTile[tone="error"] {{ background: rgba(248, 113, 113, 0.12); }}
      QLabel[role="toast-title"] {{ font-size: 15px; font-weight: 600; }}
      QFrame#searchPanel {{ background: transparent; border: 0; }}
      QLineEdit#topSearch {{ background: #1F1A1B; border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 8px;
        padding: 0 12px 0 2px; min-height: 34px; max-height: 34px; font-size: 15px; color: {c['text']}; }}
      QLineEdit#topSearch:focus {{ border: 1px solid rgba(255, 255, 255, 0.16); }}
      QWidget#searchDrop {{ background: #141416; border: 1px solid rgba(255, 255, 255, 0.09); border-radius: 14px; }}
      QLabel#searchGroup {{ color: {c['muted']}; font-size: 11px; font-weight: 700; letter-spacing: 1px;
        padding: 8px 12px 2px 12px; }}
      QLabel#updateTitle {{ font-size: 19px; font-weight: 700; }}
      QLabel#updateCode {{ color: {c['muted']}; font-size: 13px; }}
      QFrame#updateNotes {{ background: transparent; border: 1px solid {c['border']}; border-radius: 10px; }}
      QFrame#updateWarning {{ background: rgba(251, 191, 36, 0.07); border: 1px solid rgba(251, 191, 36, 0.35);
        border-radius: 10px; }}
      QLineEdit#searchField {{ min-height: 46px; font-size: 15px; border-radius: 10px; }}
      QLineEdit#bigField {{ min-height: 50px; font-size: 20px; font-weight: 600; border-radius: 12px; padding: 0 16px; }}
      QPushButton#result {{ background: transparent; border: 0; border-radius: 10px; padding: 0; text-align: left;
        min-height: 52px; }}
      QPushButton#result:hover {{ background: rgba(255, 255, 255, 0.06); }}
      QPushButton#result:checked {{ background: rgba(229, 32, 46, 0.16); }}
      QLabel#resultTile {{ background: rgba(229, 32, 46, 0.16); border-radius: 10px; }}
      QWidget#notesList {{ background: transparent; }}
      QPushButton[scale="small"] {{ min-height: 28px; max-height: 28px; padding: 0 12px; font-size: 13px;
        border-radius: 8px; }}
      QFrame#setup {{ background: {c['surface']}; border: 1px solid #3A2226; border-radius: 14px; }}
      QFrame#guide {{ background: {c['elevated']}; border: 1px solid {c['border']}; border-radius: 18px; }}
      QLabel[role="guide-title"] {{ font-size: 22px; font-weight: 600; }}
      QLabel[role="step"] {{ color: {c['secondary']}; font-size: 12px; }}
      QLabel[role="step"][current="true"] {{ color: {c['text']}; font-weight: 500; }}
      QFrame#option {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 14px; }}
      QFrame#option[hover="true"] {{ background: {c['elevated']}; }}
      QFrame#reassure {{ background: {c['elevated']}; border: 1px solid {c['hover']}; border-radius: 12px; }}
      QLabel[role="eyebrow"] {{ color: {c['accentHighlight']}; font-size: 13px; font-weight: 700; letter-spacing: 2.5px; }}
      QLabel[role="chip"] {{ color: {c['text']}; font-size: 12px; font-weight: 500; background: {c['hover']};
        border: 1px solid {c['border']}; border-radius: 11px; padding: 3px 11px; }}
      QFrame#invite {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 9px; }}
      QFrame#modResult {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 12px; }}
      QLabel#modPicture[big="true"] {{ background: rgba(255, 255, 255, 0.04); border-radius: 10px; }}


      QWidget#settingEditRow {{ border-bottom: 1px solid {c['border']}; }}
      QWidget#switchTile {{ background: {c['elevated']}; border: 1px solid {c['border']}; border-radius: 12px; }}
      QWidget#switchTile:hover {{ background: {c['hover']}; }}
      QWidget#switchTile[on="true"] {{ background: rgba(229, 32, 46, 0.08); border-color: rgba(229, 32, 46, 0.45); }}
      QWidget#paceCard {{ background: {c['elevated']}; border: 1px solid {c['border']}; border-radius: 12px; }}
      QWidget#paceCard:hover {{ background: {c['hover']}; }}
      QWidget#paceCard[chosen="true"] {{ background: rgba(229, 32, 46, 0.12); border-color: {c['accent']}; }}
      QLabel#changedMark {{ color: {c['accentHighlight']}; font-weight: 600; }}
      QPushButton {{
        color: {c['text']}; background: {c['hover']}; border: 1px solid {c['border']};
        border-radius: 10px; padding: 8px 14px; min-height: 20px; font-size: 13px; font-weight: 500;
      }}
      QPushButton[soft="true"] {{ background: transparent; border: 0; padding: 0; min-height: 0; }}
      /* build13 feedback: a button's hover is the fading tint (pop.Tint), not an instant change of colour */
      QPushButton:pressed {{ background: {c['elevated']}; }}
      QPushButton:disabled {{ color: {c['muted']}; background: {c['elevated']}; border-color: {c['hover']}; }}
      QPushButton[kind="primary"] {{ background: {c['accentAction']}; border-color: {c['accentAction']}; color: #FFFFFF; }}
      QPushButton[kind="primary"]:pressed {{ background: #A8141F; }}
      QPushButton[kind="primary"]:disabled {{ background: #3A2226; border-color: #3A2226; color: #B9A3A6; }}
      QPushButton[kind="danger"] {{ background: #B3202F; border-color: #B3202F; color: #FFFFFF; }}
      /* Home's game votes (21 Dec): a round pill; voted, it fills with the accent so it reads at a glance */
      QPushButton[vote="true"] {{ border-radius: 14px; padding: 4px 14px; min-height: 18px; }}
      QPushButton[vote="true"][voted="true"] {{ background: {c['accentAction']}; border-color: {c['accentAction']};
        color: #FFFFFF; font-weight: 600; }}
      QPushButton[scale="large"] {{ min-height: 40px; max-height: 40px; padding: 0 18px; border-radius: 10px; }}
      QPushButton[scale="hero"] {{ min-height: 42px; max-height: 42px; padding: 0 20px; border-radius: 12px;
                                   font-size: 15px; font-weight: 600; }}
      QPushButton[kind="danger"]:disabled {{ background: #2A1518; border-color: #2A1518; color: #8A6A6E; }}
      QPushButton[kind="ghost"], QPushButton[kind="nav"], QPushButton[kind="link"],
      QPushButton[kind="quiet-danger"], QPushButton[kind="disclosure"] {{
        background: transparent; border-color: transparent; text-align: left;
      }}
      QPushButton[kind="ghost"] {{ color: {c['secondary']}; }}
      /* a save's "12 mods" (22 Dec): the chip's look, and it opens the list */
      QPushButton[kind="chip"] {{ font-size: 12px; border-radius: 11px; padding: 3px 11px; min-height: 0; }}
      QPushButton[kind="chip"]:checked {{ background: {c['elevated']}; }}
      QPushButton[kind="toast-action"] {{ background: transparent; border-color: transparent; color: {c['accentHighlight']};
        padding: 0; min-height: 0; text-align: left; font-weight: 600; }}
      QPushButton[kind="toast-action"]:hover {{ color: {c['text']}; }}
      QPushButton[kind="ghost"]:hover {{ color: {c['text']}; }}
      /* a link's minimum is its line of words: "min-height: 0" let a page taller than the window (it gets only its
         minimum height) squeeze "See what changed" until its "g" lost its bottom (22 Dec) */
      QPushButton[kind="link"] {{ color: {c['secondary']}; padding: 2px 0; min-height: 18px; }}
      QPushButton[kind="link"]:hover {{ color: {c['text']}; }}
      QPushButton[kind="quiet-danger"] {{ color: {c['error']}; padding: 2px 0; min-height: 18px; font-weight: 400; }}
      QPushButton[kind="quiet-danger"]:hover {{ color: #FCA5A5; }}
      QPushButton[kind="disclosure"] {{ color: {c['text']}; padding: 18px 24px; border-radius: 20px; font-size: 16px;
        font-weight: 600; }}
      QPushButton[kind="disclosure"]:hover {{ background: rgba(255, 255, 255, 0.03); }}
      QPushButton[kind="nav"] {{ color: {c['secondary']}; padding: 9px 10px; font-size: 14px; font-weight: 400; }}
      QPushButton[kind="nav"]:hover {{ background: {c['hover']}; color: {c['text']}; }}
      QPushButton[kind="nav"]:checked {{ color: {c['text']}; background: {c['elevated']}; font-weight: 500;
        border-left: 2px solid {c['accent']}; border-top-left-radius: 2px; border-bottom-left-radius: 2px; }}
      QPushButton[compact="true"] {{ text-align: center; padding-left: 3px; padding-right: 3px; }}
      QPushButton[iconOnly="true"] {{ text-align: center; padding-left: 0; padding-right: 0; }}
      /* a box held at its own size (components.square_icon): nothing inside but the icon, in the middle */
      {icon_boxes}
      QLineEdit {{ background: #1F1A1B; border: 1px solid rgba(255, 255, 255, 0.12);
        border-radius: 10px; padding: 0 14px; min-height: 38px; font-size: 14px; color: {c['text']};
        selection-background-color: #C81723; }}
      QLineEdit:focus {{ border: 1px solid #E5202E; }}
      QLineEdit:disabled {{ color: {c['muted']}; }}
      QPlainTextEdit {{ background: #1F1A1B; border: 1px solid rgba(255, 255, 255, 0.12);
        border-radius: 10px; padding: 8px 10px; font-size: 14px; color: {c['text']}; }}
      QPlainTextEdit:focus {{ border: 1px solid #E5202E; }}
      QTextEdit {{ background: #1F1A1B; border: 1px solid rgba(255, 255, 255, 0.12);
        border-radius: 10px; padding: 8px 10px; font-size: 14px; color: {c['text']}; }}
      QTextEdit:focus {{ border: 1px solid #E5202E; }}
      QAbstractSpinBox {{ background: #1F1A1B; border: 1px solid rgba(255, 255, 255, 0.12);
        border-radius: 10px; padding: 0 26px 0 12px; min-height: 34px; font-size: 14px; color: {c['text']};
        selection-background-color: #C81723; }}
      QAbstractSpinBox:focus {{ border: 1px solid #E5202E; }}
      QAbstractSpinBox:disabled {{ color: {c['muted']}; }}
      QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border; width: 24px;
        border: 0; border-radius: 6px; background: transparent; }}
      QAbstractSpinBox::up-button {{ subcontrol-position: top right; margin: 4px 2px 0 0; }}
      QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; margin: 0 2px 4px 0; }}
      QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{
        background: rgba(255, 255, 255, 0.06); }}
      QAbstractSpinBox::up-arrow {{ image: url("{(ASSETS / "chevron-up.svg").as_posix()}"); width: 10px; height: 10px; }}
      QAbstractSpinBox::down-arrow {{ image: url("{(ASSETS / "chevron-down.svg").as_posix()}"); width: 10px;
        height: 10px; }}
      QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::down-arrow:disabled,
      QAbstractSpinBox::up-arrow:off, QAbstractSpinBox::down-arrow:off {{ image: none; }}
      QComboBox {{ background: #1F1A1B; border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 10px; padding: 0 36px 0 14px; min-height: 38px; font-size: 14px; color: {c['text']}; }}
      QComboBox:hover {{ background: #272122; }}
      QComboBox:disabled {{ color: {c['muted']}; }}
      QComboBox::drop-down {{ border: 0; width: 32px; }}
      QComboBox::down-arrow {{ image: url("{(ASSETS / "chevron-down.svg").as_posix()}"); width: 12px; height: 12px; }}
      Select::down-arrow {{ image: none; width: 0; height: 0; }}
      QComboBox QAbstractItemView {{ background: #141416; border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 14px; padding: 6px; outline: 0; color: {c['text']};
        selection-background-color: rgba(229, 32, 46, 0.16); }}
      QComboBox QAbstractItemView::item {{ min-height: 36px; padding: 0 12px; border-radius: 9px; }}
      QComboBox QAbstractItemView::item:hover {{ background: rgba(255, 255, 255, 0.06); }}
      QCheckBox, QRadioButton {{ spacing: 10px; font-size: 14px; }}
      QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 5px; border: 1px solid rgba(255, 255, 255, 0.35);
        background: #1F1A1B; }}
      QCheckBox::indicator:checked {{ background: #C81723; border-color: #C81723;
        image: url("{(ASSETS / "check.svg").as_posix()}"); }}
      QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ border-color: {c['muted']};
        background: transparent; }}
      QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 9px; border: 1px solid rgba(255, 255, 255, 0.35);
        background: #1F1A1B; }}
      QRadioButton::indicator:checked {{ background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
        stop:0 #FFFFFF, stop:0.35 #FFFFFF, stop:0.42 #C81723, stop:1 #C81723); border-color: #C81723; }}
      QPushButton#tab {{ background: transparent; border: 0; border-radius: 8px; padding: 7px 14px; min-height: 0;
        color: {c['secondary']}; font-size: 14px; }}
      QPushButton#tab:hover {{ color: {c['text']}; }}
      QPushButton#tab:checked {{ color: #FFFFFF; font-weight: 600; }}
      QPushButton#tab:disabled, QPushButton#tab:checked:disabled {{ color: {c['muted']}; font-weight: 400; }}
      QProgressBar {{ border: 0; border-radius: 3px; background: {c['hover']}; max-height: 6px; color: transparent; }}
      QProgressBar::chunk {{ border-radius: 3px; background: {c['accent']}; }}
      QScrollArea {{ background: transparent; border: 0; }}
      QScrollBar:vertical {{ width: 9px; background: transparent; margin: 3px 1px; }}
      QScrollBar::handle:vertical {{ background: {c['border']}; min-height: 32px; border-radius: 3px; }}
      QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
      QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
      QScrollBar[idle="true"]::handle:vertical {{ background: transparent; }}
      QScrollBar:horizontal {{ height: 9px; background: transparent; margin: 1px 3px; }}
      QScrollBar::handle:horizontal {{ background: {c['border']}; min-width: 32px; border-radius: 3px; }}
      QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
      QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
      QAbstractScrollArea::corner {{ background: transparent; border: 0; }}
      QFrame#hintTip {{ background: {c['elevated']}; border: 1px solid {c['border']}; border-radius: 10px; }}
      QLabel#hintText {{ color: {c['text']}; font-size: 13px; background: transparent; }}
      QToolTip {{ background: {c['elevated']}; color: {c['text']}; border: 1px solid {c['border']};
        padding: 6px 8px; border-radius: 6px; font-size: 12px; }}
      QMenu {{ background: #141416; color: {c['text']}; border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 14px; padding: 6px; min-width: 240px; font-size: 15px; }}
      QMenu::item {{ padding: 9px 24px 9px 18px; border-radius: 9px; background: transparent; }}
      QMenu::icon {{ left: 12px; }}
      QLabel[role="menu-caption"] {{ color: {c['secondary']}; font-size: 13px; }}
      QMenu::item:selected {{ background: rgba(255, 255, 255, 0.06); }}
      QMenu::item:disabled {{ color: rgba(255, 255, 255, 0.45); background: transparent; }}
      QMenu::item:disabled:selected {{ background: transparent; }}
      QMenu::separator {{ height: 1px; background: rgba(255, 255, 255, 0.10); margin: 5px 8px; }}
      QMenu::indicator {{ width: 14px; height: 14px; left: 6px; }}
    """)
    app.setProperty("sharever.themed", True)


SWAP_MS = 200      # a sub-page or a step arriving: a short slide and fade (build14 polish)
SWAP_SHIFT = 24    # it comes in from this far to the side


class SwapSlide(QWidget):
    """A part of a page that swaps what it shows (Settings' pages, New world's steps) slides the arriving one in.

    The real widgets swap at once and stay where they end, so a click during the slide already reaches them;
    this layer only draws over them, takes no clicks, and goes away when the run ends. It is made of two
    pictures taken once: what lies under the part (the backdrop and every card it sits on) and the arriving
    part on it. Each frame copies the first and lays the second over it, shifted and faded. A
    scroll, a resize or another swap ends it at once."""

    def __init__(self, backdrop):
        super().__init__(backdrop)
        self.backdrop = backdrop
        self.part = None
        self.ground = None
        self.shot = None
        self.shift = 0
        self.value = 1.0
        self.anchor = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.animation = ClockAnimation(self, big="swap")
        self.animation.setDuration(SWAP_MS)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutCubic))
        self.animation.valueChanged.connect(self._step)
        self.animation.finished.connect(self.end)
        self.drawing = QTimer(self)
        self.drawing.setSingleShot(True)
        self.drawing.timeout.connect(self._draw_part)
        self.hide()

    @classmethod
    def of(cls, widget):
        central = getattr(widget.window(), "centralWidget", None)   # a part shown on its own has no backdrop
        backdrop = central() if callable(central) else None
        if backdrop is None or not hasattr(backdrop, "render_background"):
            return None
        slide = backdrop.findChild(cls, options=Qt.FindChildOption.FindDirectChildrenOnly)
        return slide if slide is not None else cls(backdrop)

    @classmethod
    def end_over(cls, widget):
        """Something inside a sliding part starts moving on its own (a fold opened during the slide): the slide's
        picture of the part would hide that motion and show it stale, so the slide ends and the real part shows."""
        central = getattr(widget.window(), "centralWidget", None)
        backdrop = central() if callable(central) else None
        slide = backdrop.findChild(cls, options=Qt.FindChildOption.FindDirectChildrenOnly) if backdrop else None
        part = slide.part if slide is not None else None
        if part is not None and (part is widget or part.isAncestorOf(widget)):
            slide.end()

    @staticmethod
    def seen_area(part, backdrop):
        """The part's rectangle on the backdrop, cut to the scroll area it is seen through."""
        area = QRect(part.mapTo(backdrop, QPoint(0, 0)), part.size())
        parent = part.parentWidget()
        while parent is not None and parent is not backdrop:
            if isinstance(parent, QAbstractScrollArea):
                view = parent.viewport()
                area = area.intersected(QRect(view.mapTo(backdrop, QPoint(0, 0)), view.size()))
            parent = parent.parentWidget()
        return area

    def picture(self, area):
        """An empty picture of area, opaque like the window's own."""
        ratio = self.devicePixelRatioF()
        image = QImage(area.size() * ratio, QImage.Format.Format_RGB32)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.black)
        return image

    def play(self, part, direction):
        """``part`` has just swapped what it shows; slide it in from ``direction`` (1: from the right). The
        slide is only looks: anything that goes wrong taking its pictures leaves the real part showing, with no
        slide, and never reaches the click that asked for it (build26: a page's own ``render`` stood in for
        Qt's and the click on a settings category raised)."""
        try:
            self._play(part, direction)
        except Exception:   # noqa: BLE001  no slide is always fine; a raise into a mouse event never is
            logging.getLogger(__name__).exception("swap slide skipped")
            self.give_up()

    def give_up(self):
        try:
            self.end()
        except Exception:   # noqa: BLE001
            self.part = self.ground = self.shot = None

    def _play(self, part, direction):
        self.end()
        if reduces_motion() or not part.isVisible():
            return
        # The arriving part laid out to the end before the pictures: wrapped text and opened groups settle over a
        # few passes, and a part still growing during the slide had to be taken again mid-run (two missed frames
        # on Settings' Worlds page at 4K).
        self.settle(part)
        for child in part.findChildren(QWidget):   # their styles now, not in a picture that is thrown away
            if child.isVisible():
                child.ensurePolished()
        for _ in range(3):
            # Its final size before the press ends: whoever opened it scrolls to a row in it right after (the search's
            # "Support Sharever" stayed under the window's edge while the page was still short, 25 Dec).
            size = part.size()
            self.lay_out(part)
            self.settle(part)
            if part.size() == size:
                break
        if not self.capture(part, ground_only=True):
            return
        # 0: a fade-through in place (a sub-page such as Review import), else a slide from that side.
        self.shift = 0 if direction == 0 else SWAP_SHIFT * (1 if direction > 0 else -1)
        self.value = 0.0
        self.show()
        self.raise_()
        # The first frame is the bare ground, what the slide starts from anyway; the part is drawn in the next turn.
        # Both in the press held it 20 to 30 ms longer (My game at 4K, 25 Dec).
        self.animation.stop()
        self.drawing.start(0)

    def _draw_part(self):
        """The arriving part's picture, one turn after the press, and off it goes."""
        part = self.part
        if part is None or self.shot is not None:
            return
        try:
            for _ in range(3):
                # Rows drawn for the first time can still change size (their styles apply on that first drawing):
                # take the pictures again until drawing the part changes nothing.
                size = part.size()
                if not part.isVisible() or not self.capture(part):
                    self.end()
                    return
                self.settle(part)
                if part.size() == size:
                    break
        except Exception:   # noqa: BLE001  the pictures can't be taken, or the part is gone: no slide
            logging.getLogger(__name__).exception("swap slide skipped")
            self.give_up()
            return
        self.animation.start()

    @staticmethod
    @ends_painters
    def lay_out(part):
        """Every layout and style in ``part`` as drawing it would leave them, for the price of one pixel."""
        dot = QImage(1, 1, QImage.Format.Format_RGB32)
        painter = QPainter(dot)
        try:
            QWidget.render(part, painter, QPoint(0, 0), QRegion(QRect(0, 0, 1, 1)), QWidget.RenderFlag.DrawChildren)
        finally:
            painter.end()

    @staticmethod
    def settle(part):
        steady = 0
        for _ in range(8):
            size = part.size()
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            steady = steady + 1 if part.size() == size else 0
            if steady == 2:
                break

    @ends_painters
    def capture(self, part, ground_only=False):
        """Take the two pictures of ``part`` as it is now (``ground_only``: only what lies under it); False when none
        of it is seen."""
        area = self.seen_area(part, self.backdrop)
        if area.isEmpty():
            return False
        # What lies under the part: the backdrop, then each widget between it and the part, without children.
        # Qt's own QWidget.render, by name: a widget's class can't stand its own method in for it.
        ground = self.ground if self.part is part and self.geometry() == area else None   # taken again: as it was
        if ground is None:
            ground = self.picture(area)
            painter = QPainter(ground)
            try:
                chain = []
                widget = part.parentWidget()
                while widget is not None and widget is not self.backdrop:
                    chain.append(widget)
                    widget = widget.parentWidget()
                for widget in [self.backdrop] + chain[::-1]:
                    corner = widget.mapFrom(self.backdrop, area.topLeft())
                    QWidget.render(widget, painter, QPoint(0, 0), QRegion(QRect(corner, area.size())),
                                   QWidget.RenderFlag.DrawWindowBackground)
            finally:
                painter.end()
        shot = None if ground_only else QImage(ground)   # over the ground, not over transparency: words get the
        if shot is not None:                              # edges they have on the page
            painter = QPainter(shot)
            try:
                corner = part.mapFrom(self.backdrop, area.topLeft())
                QWidget.render(part, painter, QPoint(0, 0), QRegion(QRect(corner, area.size())),
                               QWidget.RenderFlag.DrawChildren)
            finally:
                painter.end()
        self.part, self.ground, self.shot = part, ground, shot
        self.anchor = (part.mapTo(self.backdrop, QPoint(0, 0)), part.size())
        self.setGeometry(area)
        return True

    def _step(self, value):
        part = self.part
        if part is None:
            return
        try:
            where, size = part.mapTo(self.backdrop, QPoint(0, 0)), part.size()
            moved = where != self.anchor[0] or not part.isVisible()
        except RuntimeError:   # the part is gone
            moved = True
        if moved:   # a scroll, or the page went away: the real part as it is
            self.end()
            return
        try:
            taken = size == self.anchor[1] or self.capture(part)   # it filled in (a list that loaded): again
        except Exception:   # noqa: BLE001  the pictures can't be taken: the real part, no slide
            logging.getLogger(__name__).exception("swap slide ended")
            taken = False
        if not taken:
            self.give_up()
            return
        self.value = float(value)
        self.update()

    def end(self):
        if self.animation.state() != ClockAnimation.State.Stopped:
            self.animation.stop()
        self.drawing.stop()
        self.part = self.ground = self.shot = None
        self.hide()

    @property
    def running(self):
        return self.part is not None

    @ends_painters
    def paintEvent(self, event):
        if self.ground is None:
            return
        painter = QPainter(self)
        painter.drawImage(0, 0, self.ground)
        if self.shot is not None:
            painter.setOpacity(self.value)
            painter.drawImage(QPointF(self.shift * (1.0 - self.value), 0), self.shot)
        painter.end()


def slide_in(part, direction):
    """``part`` has just swapped what it shows: slide the arriving one in (see SwapSlide)."""
    try:
        slide = SwapSlide.of(part)
    except Exception:   # noqa: BLE001  no slide; the swap itself already happened
        logging.getLogger(__name__).exception("swap slide skipped")
        return
    if slide is not None:
        slide.play(part, direction)


class Spotlight(QWidget):
    """Help's "Take me there" (build13 plan): an accent ring around the control an answer is about, that
    shows for a moment and fades. It never takes a click; with motion reduced it just shows, then goes."""

    HOLD_MS = 900
    FADE_MS = 700
    RING = 6

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.level = 0.0
        self.target = None
        self.fade = ClockAnimation(self)   # on the display clock, not Qt's 60 Hz timer (build14 audit)
        self.fade.setDuration(self.FADE_MS)
        self.fade.setStartValue(1.0)
        self.fade.setEndValue(0.0)
        self.fade.valueChanged.connect(self._fade)
        self.fade.finished.connect(self.hide)
        self.wait = QTimer(self)
        self.wait.setSingleShot(True)
        self.wait.timeout.connect(self._start_fade)
        self.keeper = QTimer(self)   # only while it shows: the page may scroll, resize or change under it
        self.keeper.setInterval(30)
        self.keeper.timeout.connect(self._keep_up)
        self.hide()

    def _place(self):
        """Around the control as it stands now; False once it isn't on screen any more."""
        from shiboken6 import isValid
        if self.target is None or not isValid(self.target) or not self.target.isVisible():
            return False
        corner = self.target.mapTo(self.parentWidget(), QPoint(0, 0))
        ring = self.RING
        self.setGeometry(QRect(corner, self.target.size()).adjusted(-ring, -ring, ring, ring))
        return True

    def _keep_up(self):
        if not self._place():
            self.hide()

    def hideEvent(self, event):   # noqa: N802
        super().hideEvent(event)
        self.keeper.stop()
        self.wait.stop()
        self.fade.stop()

    def show_on(self, widget):
        self.target = widget
        if not self._place():   # a page rebuilt meanwhile
            return False
        self.fade.stop()
        self.level = 1.0
        self.show()
        self.raise_()
        self.update()
        self.wait.start(self.HOLD_MS)
        self.keeper.start()
        return True

    def _start_fade(self):
        if reduces_motion():
            self.hide()
            return
        self.fade.start()

    def _fade(self, value):
        self.level = float(value)
        self.update()

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colour = QColor(COLORS["accent"])
        colour.setAlphaF(0.95 * self.level)
        pen = QPen(colour, 2.5)
        painter.setPen(pen)
        glow = QColor(COLORS["accent"])
        glow.setAlphaF(0.14 * self.level)
        painter.setBrush(glow)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), 12, 12)
        painter.end()
