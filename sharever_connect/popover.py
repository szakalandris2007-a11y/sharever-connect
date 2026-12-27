"""One popup for every menu and panel (build9 feedback: menus that jumped, flickered and opened again when their
own button was pressed to close them).

Until 0.4.9 each menu was a native popup window that unfolded with a window mask and opacity, and played its
close as a picture over the main window: two different surfaces, so the close jumped at 150 %; and whether a press
on the button closed it depended on which widget opened it. Now every menu, panel and select list is a Popover:

- It lives inside the main window, above the pages. Its position, size and look never change while it animates;
  only one number does, from 0 (closed) to 1 (open), and every change starts from wherever that number is.
- Open: a fade and a scale from 0.96, from the corner nearest its button, 200 ms ease-out.
  Close: a fade and a scale to 0.98, 140 ms ease-in. While it moves it is painted from one picture of itself.
- One input filter, only while it is open or closing, decides what a press does: on its button it closes (and
  the press goes no further, so the button can't open it again); on its button while closing it opens again
  from where it is; anywhere else, Esc, the window moving or losing focus, it closes. A second press within a
  double-click of opening does nothing, so a double-click never flashes it.
- Chevron turns a small arrow 180° in 200 ms (ease-in-out), started by the same open or close, and it turns
  back from wherever it is.
"""

import time

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, \
    QVariantAnimation, Signal
from PySide6.QtGui import QAction, QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget, QWidgetAction

OPEN_MS = 200
CLOSE_MS = 140
CHEVRON_MS = 200
OPEN_FROM = 0.96
CLOSE_TO = 0.98
GAP = 8          # between the button and the popup
EDGE = 8         # the popup keeps this far inside the window
RADIUS = 12
FILL = QColor(20, 20, 22)               # #141416, the menus' surface: near-black, not brownish (build13 feedback)
BORDER = QColor(255, 255, 255, 23)      # white 9 %
ROW_HOVER = QColor(255, 255, 255, 15)   # white 6 %
SEPARATOR = QColor(255, 255, 255, 26)   # white 10 %


from .frame_clock import ClockAnimation
from .painting import ends_painters
from .plain_buttons import QPushButton


def _reduced():
    try:
        from .components import reduces_motion
        return reduces_motion()
    except Exception:   # noqa: BLE001
        return False


def _curve(kind):
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    points = {"out": ((0.0, 0.0), (0.2, 1.0)), "in": ((0.4, 0.0), (1.0, 1.0)),
              "inout": ((0.42, 0.0), (0.58, 1.0))}[kind]
    curve.addCubicBezierSegment(QPointF(*points[0]), QPointF(*points[1]), QPointF(1.0, 1.0))
    return curve


class Motion(QObject):
    """One animated number that always turns around from where it is."""

    changed = Signal(float)
    finished = Signal()

    def __init__(self, parent, value=0.0, name=""):
        super().__init__(parent)
        self.value = value
        self.target = value
        self.animation = None
        self.name = name   # set: a late frame is written to the log (frame_log)

    @property
    def running(self):
        return self.animation is not None

    def to(self, target, ms, curve):
        self.target = target
        self.stop()
        if ms <= 0 or _reduced() or abs(self.value - target) < 1e-6:
            self._set(target)
            self.finished.emit()
            return
        animation = ClockAnimation(self)   # ticks at the display's refresh rate
        animation.setStartValue(float(self.value))
        animation.setEndValue(float(target))
        # The full run takes ``ms``; a turn half way takes half: the speed stays the same.
        animation.setDuration(max(16, round(ms * abs(target - self.value))))
        animation.setEasingCurve(_curve(curve))
        animation.valueChanged.connect(lambda value: self._set(float(value)))
        animation.finished.connect(lambda a=animation: self._done(a))
        self.animation = animation
        if self.name:
            from .frame_log import FRAMES
            FRAMES.start(self.name)
            animation.valueChanged.connect(lambda _value: FRAMES.frame(self.name))
        animation.start()

    def stop(self):
        if self.animation is not None:
            old, self.animation = self.animation, None
            old.stop()
            old.deleteLater()

    def finish(self):
        if self.animation is not None:
            self.stop()
            self._set(self.target)
            self.finished.emit()

    def _set(self, value):
        self.value = value
        self.changed.emit(value)

    def _done(self, animation):
        if animation is self.animation:
            self.animation = None
            self._set(self.target)
            animation.deleteLater()
            self.finished.emit()


class Chevron(QLabel):
    """A small arrow that points down when closed and up when open, turning in 200 ms (ease-in-out)."""

    def __init__(self, size=14, tone="secondary", parent=None, box=None):
        super().__init__(parent)
        self.size_ = size
        self.tone = tone
        self.setFixedSize(box or size + 4, box or size + 4)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.motion = Motion(self, name="chevron")
        self.motion.changed.connect(lambda _value: self.update())
        self._picture = None

    @property
    def angle(self):
        return 180.0 * self.motion.value

    def set_open(self, opened, animate=True):
        self.motion.to(1.0 if opened else 0.0, CHEVRON_MS if animate else 0, "inout")

    def picture(self):
        if self._picture is None:
            from .components import icon
            self._picture = icon("Expand", self.tone, self.size_).pixmap(self.size_, self.size_)
        return self._picture

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(self.width() / 2, self.height() / 2)
        painter.rotate(self.angle)
        picture = self.picture()
        ratio = picture.devicePixelRatio() or 1.0
        w, h = picture.width() / ratio, picture.height() / ratio
        painter.drawPixmap(QRectF(-w / 2, -h / 2, w, h), picture, QRectF(picture.rect()))
        painter.end()


class Popover(QWidget):
    """A popup inside the window (see the module notes). ``content`` is any widget; ``trigger`` the button."""

    aboutToShow = Signal()
    aboutToHide = Signal()
    opened = Signal()
    closed = Signal()
    progress = Signal(float)

    def __init__(self, trigger=None, content=None, name="popup", width=None, padding=6):
        super().__init__(None)
        self.trigger = trigger
        self.setObjectName(name)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fixed_width = width
        self.body = QWidget(self)
        self.body.setObjectName(f"{name}Body")
        self.column = QVBoxLayout(self.body)
        self.column.setContentsMargins(padding, padding, padding, padding)
        self.column.setSpacing(0)
        self.content = None
        if content is not None:
            self.set_content(content)
        self.motion = Motion(self, name="popup")
        self.motion.changed.connect(self._step)
        self.motion.finished.connect(self._settled)
        self.state = "closed"
        self.face = None
        self.origin = QPointF(0, 0)
        self.anchor = None   # the rect it was opened at, when that isn't its button
        self.align = "right"
        self.vertical = "below"
        self.opened_at = 0.0
        self.watching = False
        self.chevron = None
        self.restore_focus = None
        self.hide()

    # Content ----------------------------------------------------------------------------------------------
    def set_content(self, content):
        if self.content is not None and self.content is not content:
            self.column.removeWidget(self.content)
            self.content.setParent(None)
        self.content = content
        if content is not None and content.parent() is not self.body:
            self.column.addWidget(content)

    def isVisible(self):   # noqa: N802 - Qt naming, as QMenu callers expect
        return self.state in ("opening", "open")

    def is_open(self):
        return self.state in ("opening", "open")

    # Placement ----------------------------------------------------------------------------------------------
    def host(self):
        import shiboken6
        if self.trigger is not None and shiboken6.isValid(self.trigger) and self.trigger.window() is not None:
            return self.trigger.window()
        return self.parentWidget()

    def place(self, anchor_rect=None, align=None, vertical=None):
        """Below (or above) the button, its right, left or centre on the button's; the other side when there's
        no room."""
        host = self.host()
        if host is None:
            return
        if self.parentWidget() is not host:
            self.setParent(host)
            self.hide()
        self.align = align or self.align
        self.vertical = vertical or self.vertical
        if anchor_rect is None and self.trigger is not None:
            anchor_rect = QRect(self.trigger.mapTo(host, QPoint(0, 0)), self.trigger.size())
        anchor_rect = anchor_rect or QRect(host.width() // 2, host.height() // 2, 0, 0)
        if self.fixed_width:
            self.body.setFixedWidth(self.fixed_width)
        # Measured fresh: while closed, the popup's layouts missed what changed in it (a hint's new words).
        from .components import fresh_layouts
        fresh_layouts(self.body)
        self.body.adjustSize()
        size = self.body.sizeHint().expandedTo(self.body.minimumSizeHint())
        if self.fixed_width:
            size.setWidth(self.fixed_width)
        if self.body.hasHeightForWidth():   # wrapped words: exactly as tall as they are at the width it gets
            size.setHeight(max(self.body.heightForWidth(size.width()), self.body.minimumSizeHint().height()))
        size = size.boundedTo(QSize(max(80, host.width() - 2 * EDGE), max(60, host.height() - 2 * EDGE)))
        self.body.resize(size)
        if self.align == "left":
            x = anchor_rect.left()
        elif self.align == "center":
            x = anchor_rect.center().x() - size.width() // 2
        else:
            x = anchor_rect.right() + 1 - size.width()
        below = anchor_rect.bottom() + 1 + GAP
        above = anchor_rect.top() - GAP - size.height()
        if self.vertical == "above":
            downwards = above < EDGE and below + size.height() <= host.height() - EDGE
        else:
            downwards = below + size.height() <= host.height() - EDGE or above < EDGE
        y = below if downwards else above
        x = max(EDGE, min(x, host.width() - EDGE - size.width()))
        y = max(EDGE, min(y, host.height() - EDGE - size.height()))
        self.setGeometry(x, y, size.width(), size.height())
        # The corner nearest the button: the popup grows out of it.
        ox = size.width() if anchor_rect.center().x() >= x + size.width() / 2 else 0
        oy = 0 if downwards else size.height()
        self.origin = QPointF(ox, oy)

    # Opening and closing ----------------------------------------------------------------------------------
    def told_to_show(self):
        """What listens to aboutToShow has spoken: a menu takes over what it changed."""

    def open(self, anchor_rect=None, align=None, vertical=None):
        if not isinstance(anchor_rect, QRect):
            # Connected straight to a button's clicked(bool), the "checked" False came in as the anchor and
            # every ⋯ menu opened in the middle of the window, not at its button (build12): only a rect is one.
            anchor_rect = None
        if self.state == "open":
            return
        if self.state == "closed":
            self.motion.name = self._called()
            self.aboutToShow.emit()
            self.told_to_show()
            self.anchor = anchor_rect
            self.place(anchor_rect, align, vertical)
            self.opened_at = time.monotonic()
            focus = QApplication.focusWidget()
            self.restore_focus = focus if focus is not None and not self.isAncestorOf(focus) else None
            self.face = self._picture()
            self.body.hide()
            self.show()
            self.raise_()
            self._watch(True)
        elif self.face is None:   # opening again while it closes: from where it is
            self.face = self._picture()
            self.body.hide()
        self.state = "opening"
        if self.chevron is not None:
            self.chevron.set_open(True)
        self.motion.to(1.0, OPEN_MS, "out")

    def _called(self):
        """What the log calls it when one of its frames is late (frame_log): its own name, or the part of Connect its
        button is in. Never the words on it: they can be a friend's or a world's name."""
        name = self.objectName()
        if name not in ("", "popup"):
            return f"popup {name}"
        part = self.trigger if isinstance(self.trigger, QWidget) else None
        while part is not None:
            home, _, module = type(part).__module__.rpartition(".")
            if home.startswith("sharever_connect") and module not in ("components", "popover", "theme"):
                return f"popup in {type(part).__name__}"
            part = part.parentWidget()
        return "popup"

    def popup(self, _point=None):
        """QMenu's call, kept for old callers: opens under its button."""
        self.open()

    def close_popup(self, animate=True):
        if self.state in ("closed", "closing"):
            if not animate and self.state == "closing":
                self.motion.finish()
            return
        self.aboutToHide.emit()
        self.state = "closing"
        if self.face is None:
            self.face = self._picture()
        self.body.hide()
        if self.chevron is not None:
            self.chevron.set_open(False, animate)
        focus = QApplication.focusWidget()
        if focus is not None and self.isAncestorOf(focus) and self.restore_focus is not None:
            try:
                self.restore_focus.setFocus(Qt.FocusReason.PopupFocusReason)
            except RuntimeError:
                pass
        self.motion.to(0.0, CLOSE_MS if animate else 0, "in")

    def hide_now(self):
        self.close_popup(animate=False)

    def toggle(self):
        if self.is_open():
            self.close_popup()
        else:
            self.open()

    def _step(self, value):
        self.progress.emit(value)
        self.update()

    def _settled(self):
        if self.state == "opening" and self.motion.value >= 1.0:
            self.state = "open"
            self.face = None
            self.body.show()
            self.update()
            first = self._first_focus()
            if first is not None:
                first.setFocus(Qt.FocusReason.PopupFocusReason)
            self.opened.emit()
        elif self.state == "closing" and self.motion.value <= 0.0:
            self.state = "closed"
            self.face = None
            self._watch(False)
            QWidget.hide(self)
            self.closed.emit()

    def _first_focus(self):
        for child in self.body.findChildren(QWidget):
            if child.isVisibleTo(self.body) and child.focusPolicy() & Qt.FocusPolicy.TabFocus and child.isEnabled():
                return child
        return None

    @ends_painters
    def _picture(self):
        """The whole popup, surface and words, as one picture at the screen's pixel ratio."""
        ratio = self.devicePixelRatioF() or 1.0
        picture = QPixmap(max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio)))
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._surface(painter)
        self.body.render(painter, QPoint(0, 0), renderFlags=QWidget.RenderFlag.DrawChildren)
        painter.end()
        return picture

    def _surface(self, painter):
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
        painter.setPen(QPen(BORDER, 1))
        painter.setBrush(FILL)
        painter.drawPath(path)

    def scale(self):
        """How large the face is painted: from 0.96 while opening, towards 0.98 while closing."""
        start = OPEN_FROM if self.state == "opening" else CLOSE_TO
        return start + (1.0 - start) * self.motion.value

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.face is None:
            self._surface(painter)
            painter.end()
            return
        value = self.motion.value
        scale = self.scale()
        painter.setOpacity(max(0.0, min(1.0, value)))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(self.origin)
        painter.scale(scale, scale)
        painter.translate(-self.origin)
        painter.drawPixmap(QRectF(self.rect()), self.face, QRectF(self.face.rect()))
        painter.end()

    # Input --------------------------------------------------------------------------------------------------
    def _watch(self, on):
        app = QApplication.instance()
        if app is None or on == self.watching:
            return
        self.watching = on
        if on:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)

    def on_trigger(self, point):
        trigger = self.trigger
        try:
            return (trigger is not None and trigger.isVisible()
                    and trigger.rect().contains(trigger.mapFromGlobal(point)))
        except RuntimeError:   # the button was deleted
            return False

    def inside(self, point):
        return self.isVisible() and self.rect().contains(self.mapFromGlobal(point))

    def eventFilter(self, watched, event):
        try:
            return self._filter(watched, event)
        except RuntimeError:   # its button or window was deleted: stop watching
            self.watching = True
            self._watch(False)
            return False

    def _filter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            point = event.globalPosition().toPoint()
            if self.state != "closed" and self.inside(point) and self.state != "closing":
                return False
            if self.on_trigger(point):
                quick = time.monotonic() - self.opened_at < min(0.3, QApplication.doubleClickInterval() / 1000)
                if self.state in ("opening", "open"):
                    if not quick:
                        self.close_popup()
                elif self.state == "closing":
                    self.open()
                return True   # the button never sees it: it can't open the popup again
            if self.state in ("opening", "open"):
                self.close_popup()
            return False
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape and self.is_open():
            self.close_popup()
            return True
        if kind == QEvent.Type.Wheel and self.is_open():
            if not self.inside(event.globalPosition().toPoint()):
                self.close_popup()
            return False
        if watched is self.host() and kind in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowDeactivate,
                                               QEvent.Type.Hide):
            if self.is_open():
                self.close_popup(animate=kind not in (QEvent.Type.Hide,))
            return False
        return False


# Menus ----------------------------------------------------------------------------------------------------
def refuse(action, why=""):
    """Turn a menu's action off and say why, or on again with no ``why``. The one place a reason comes from: a PopMenu
    shows it on a line under the row's words. An action's tooltip says what it does; it is never shown as a reason."""
    changed = action.isEnabled() == (not why) and (action.property("why") or "") != why
    action.setProperty("why", why)
    action.setEnabled(not why)
    if changed:
        action.changed.emit()   # off as before, for another reason: Qt says nothing of a property
    return action


def refuse_native(action, words, why=""):
    """The same for Windows' own menu (the tray's), whose rows have one line: the reason follows the words."""
    action.setText(f"{words} ({why})" if why else words)
    return refuse(action, why)


@ends_painters
def dimmed(pixmap, strength):
    """``pixmap`` at ``strength`` of itself (0 to 1): a refused row's icon."""
    out = QPixmap(pixmap.size())
    out.setDevicePixelRatio(pixmap.devicePixelRatio())
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setOpacity(strength)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return out


class MenuRow(QPushButton):
    """One row of a PopMenu: icon, words and, for a checkable action, a check. An action's ``detail`` property is
    a short line under its words (board M21: what each presence choice means); its ``badge`` property, a count
    above 0, a small numeric badge on the right (in place of ``rightText``). A row that is off is dimmer, has no
    hover shade and no hand, and its reason (``refuse``) stands on the line under its words."""

    OFF_STRENGTH = 0.38    # its icon; its words the same (QLabel#menuRowText:disabled)
    DETAIL_WIDTH = 260     # px a line under the words asks for before it wraps, in a menu of no fixed width

    def __init__(self, action, menu):
        super().__init__()
        self.action = action
        self.menu = menu
        self.setObjectName("menuRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)   # mouse only (the owner): no keyboard highlight
        self.setFlat(True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 16, 0)
        layout.setSpacing(10)
        self.mark = QLabel()
        self.mark.setFixedSize(16, 16)
        self.mark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.mark)
        self.words = QLabel()
        self.words.setTextFormat(Qt.TextFormat.PlainText)   # a world's or crew's name can be in it
        self.words.setObjectName("menuRowText")
        self.words.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        column.addWidget(self.words)
        self.detail = QLabel()
        self.detail.setObjectName("menuRowDetail")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.detail.hide()
        column.addWidget(self.detail)
        self.column = column
        layout.addLayout(column, 1)
        self.badge = QLabel()
        self.badge.setObjectName("menuBadge")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.badge.hide()
        layout.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.right = QLabel()
        self.right.setObjectName("menuRowRight")
        self.right.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.right.hide()
        layout.addWidget(self.right)
        self.setMinimumHeight(38)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.shade = Motion(self, 0.0)   # the hover background fades in 120 ms (no grow: design spec A)
        self.shade.changed.connect(lambda _value: self.update())
        self.clicked.connect(self.choose)
        self.sync()

    HOVER_MS = 120

    def sizeHint(self):   # noqa: N802 - the row is as wide as its icon, words and right-hand text
        hint = self.layout().sizeHint().expandedTo(QSize(0, self.minimumHeight()))
        if self.detail.isHidden():
            return hint
        self.detail.ensurePolished()   # its own small letters: a wrapped label's hint is a narrow guess
        line = min(self.DETAIL_WIDTH, self.detail.fontMetrics().horizontalAdvance(self.detail.text()) + 2)
        width = hint.width() - self.column.sizeHint().width() + max(self.words.sizeHint().width(), line)
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):   # noqa: N802
        if not self.detail.isHidden():   # the detail wraps: only its words' width is needed
            return QSize(self.layout().minimumSize().width(), self.minimumHeight())
        return self.sizeHint()

    def hasHeightForWidth(self):   # noqa: N802
        return not self.detail.isHidden()

    def heightForWidth(self, width):   # noqa: N802
        return max(self.minimumHeight(), self.layout().totalHeightForWidth(width))

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.isEnabled():
            self.shade.to(1.0, self.HOVER_MS, "out")

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if not self.hasFocus():
            self.shade.to(0.0, self.HOVER_MS, "out")

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.shade.to(1.0, self.HOVER_MS, "out")

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if not self.underMouse():
            self.shade.to(0.0, self.HOVER_MS, "out")

    @ends_painters
    def paintEvent(self, _event):
        if self.shade.value <= 0.001:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, round(15 * self.shade.value)))
        painter.drawRoundedRect(QRectF(self.rect()), 9, 9)
        painter.end()

    def sync(self):
        """The row as its action is now. True when the line under its words changed, so its height may have."""
        action, on = self.action, self.action.isEnabled()
        words = action.text()   # shown as written: a PopMenu has no shortcut marks
        self.words.setText(words)
        tip = action.toolTip() if on else words   # what it does is no reason why it is off
        self.setToolTip(tip if tip != words and tip != QAction(words).toolTip() else "")   # not Qt's own copy of the words
        if self.isEnabled() != on:
            self.setEnabled(on)
        hand = Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.ArrowCursor
        if self.cursor().shape() != hand:
            self.setCursor(hand)
        if not on and self.shade.value > 0:
            self.shade.to(0.0, 0, "out")
        badge = action.property("badge")
        count = badge if isinstance(badge, int) and not isinstance(badge, bool) and badge > 0 else 0
        self.badge.setText(str(count) if count < 100 else "99+")
        self.badge.setVisible(bool(count))
        right = "" if badge is not None else action.property("rightText") or ""   # a badge takes its place
        self.right.setText(right)
        self.right.setVisible(bool(right))
        detail = (not on and action.property("why")) or action.property("detail") or ""
        moved = detail != self.detail.text() or bool(detail) == self.detail.isHidden()
        if moved:
            self.detail.setText(detail)
            self.detail.setVisible(bool(detail))
            self.layout().setContentsMargins(12, 8 if detail else 0, 16, 8 if detail else 0)
            self.updateGeometry()
        self.setAccessibleName(words + (f", {count} waiting" if count else f", {right}" if right else "")
                               + (f". {detail}" if detail else ""))
        from .components import icon
        picture = QPixmap()
        if action.isCheckable():
            if action.isChecked():
                picture = icon("Check", "accentHighlight", 14).pixmap(14, 14)
        elif not action.icon().isNull():
            picture = action.icon().pixmap(16, 16)
        self.mark.setPixmap(picture if on or picture.isNull() else dimmed(picture, self.OFF_STRENGTH))
        self.mark.setVisible(self.menu.has_marks)
        return moved

    def choose(self):
        if not self.action.isEnabled():
            return
        self.menu.close_popup()
        action = self.action
        QTimer.singleShot(0, action.trigger)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.choose()
            return
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.menu.move_focus(self, 1 if event.key() == Qt.Key.Key_Down else -1)
            return
        super().keyPressEvent(event)


class Separator(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("menuSeparator")
        self.setFixedHeight(11)

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(QRect(8, 5, self.width() - 16, 1), SEPARATOR)
        painter.end()


class PopMenu(Popover):
    """A Popover with QMenu's way of adding things (addAction, addSeparator, QWidgetAction, actions(), clear())."""

    def __init__(self, trigger=None, name="popup", width=None):
        self.list = QWidget()
        self.list.setObjectName("menuList")
        self.rows_layout = QVBoxLayout(self.list)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(2)
        super().__init__(trigger, self.list, name, width, padding=6)
        self._actions = []
        self.rows = []
        self.dirty = True
        self.has_marks = False
        self.setMinimumWidth(0)
        self.aboutToShow.connect(self._rebuild_if_needed)

    def setToolTipsVisible(self, _visible):   # noqa: N802 - QMenu's name: rows always show their action's tip
        return None

    def addAction(self, *args):   # noqa: N802 - QMenu's name
        if len(args) == 1 and isinstance(args[0], QAction):
            action = args[0]
        else:
            icon_, text, slot = None, "", None
            rest = list(args)
            if rest and not isinstance(rest[0], str):
                icon_ = rest.pop(0)
            if rest:
                text = rest.pop(0)
            if rest:
                slot = rest.pop(0)
            action = QAction(text, self)
            if icon_ is not None:
                action.setIcon(icon_)
            if slot is not None:
                action.triggered.connect(lambda checked=False, s=slot: s())
        if action.parent() is None:
            action.setParent(self)
        self._actions.append(action)
        action.changed.connect(self._changed)
        self.dirty = True
        return action

    def addSeparator(self):   # noqa: N802
        action = QAction(self)
        action.setSeparator(True)
        return self.addAction(action)

    def actions(self):
        return list(self._actions)

    def clear(self):
        for action in self._actions:
            if action.parent() is self and not isinstance(action, QWidgetAction):
                action.deleteLater()
        self._actions = []
        self.dirty = True

    def removeAction(self, action):   # noqa: N802
        if action in self._actions:
            self._actions.remove(action)
            self.dirty = True

    def isEmpty(self):   # noqa: N802
        return not self._actions

    def sizeHint(self):
        self._rebuild_if_needed()
        return self.body.sizeHint()

    def _changed(self):
        # A row follows its action's words, tick and state (MenuRow.sync); only a different set of visible
        # actions builds the rows again (a select's tick moving rebuilt every row on each opening).
        if tuple(action for action in self._actions if action.isVisible()) != getattr(self, "_built", None):
            self.dirty = True
        if self.is_open() and any([row.sync() for row in self.rows if isinstance(row, MenuRow)]):
            self.place(self.anchor)   # a line under a row came or went: as tall as its rows are now
            if self.face is not None:
                self.face = self._picture()

    def told_to_show(self):
        self._rebuild_if_needed()   # an entry switched on or off, or a new reason, by a listener that came later

    def _rebuild_if_needed(self):
        if not self.dirty:
            for row in self.rows:
                if isinstance(row, MenuRow):
                    row.sync()
            return
        self.dirty = False
        for row in self.rows:
            self.rows_layout.removeWidget(row)
            if isinstance(row, (MenuRow, Separator)):
                row.hide()   # gone now: until the deferred delete runs it would still paint over the new rows
                row.deleteLater()
            else:
                row.setParent(None)
                row.hide()
        self.rows = []
        visible = [action for action in self._actions if action.isVisible()]
        self._built = tuple(visible)
        self.has_marks = any(a.isCheckable() or not a.icon().isNull() for a in visible if not a.isSeparator())
        previous_separator = True
        for action in visible:
            if action.isSeparator():
                if previous_separator:
                    continue
                row = Separator()
                previous_separator = True
            elif isinstance(action, QWidgetAction) and action.defaultWidget() is not None:
                row = action.defaultWidget()
                previous_separator = False
            else:
                row = MenuRow(action, self)
                previous_separator = False
            self.rows_layout.addWidget(row)
            if row.isHidden():
                row.show()   # only once it is in the menu: shown before, it is a window of its own for a moment
            self.rows.append(row)
        while self.rows and isinstance(self.rows[-1], Separator):
            self.rows_layout.removeWidget(self.rows[-1])
            last = self.rows.pop()
            last.hide()
            last.deleteLater()

    def move_focus(self, row, step):
        rows = [r for r in self.rows if isinstance(r, MenuRow) and r.isEnabled()]
        if row in rows:
            rows[(rows.index(row) + step) % len(rows)].setFocus(Qt.FocusReason.TabFocusReason)

    def trigger_text(self, text):
        """Choose the action called ``text`` (tests, keyboard helpers)."""
        for action in self._actions:
            if action.text() == text and action.isEnabled():
                action.trigger()
                return action
        return None
