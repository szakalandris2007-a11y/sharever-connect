"""Hover grows a control a little and a click pops it (build9 feedback: "hover is just a bad highlight").

The scale is painted around the control's centre by a graphics effect that exists only while the control is
off its resting size; the layout never changes, nothing is re-polished and only the control's own rect (plus
4 px) is repainted. Every run is a ClockAnimation, so all of them tick on Connect's one display-rate clock.

Sizes (design spec A): buttons and pills grow to 1.03 and press to 0.97; icon buttons 1.08 / 0.92; cards and
tiles 1.012 / 0.99. Hover in 140 ms on cubic-bezier(0, 0, 0.2, 1), out 180 ms and press 80 ms on the same; the release pops
past the hover size and settles in 220 ms (to 1.00 when the pointer has left). With Windows' "Show animations
in Windows" off nothing scales."""

import shiboken6
from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QAbstractButton, QGraphicsEffect, QWidget

from .painting import ends_painters

HOVER_IN_MS = 140
HOVER_OUT_MS = 180
PRESS_MS = 80
RELEASE_MS = 220
MARGIN = 4            # room the grown face may take outside the control

SCALES = {            # kind: (hover, press)
    "button": (1.03, 0.97),
    "icon": (1.08, 0.92),
    "card": (1.012, 0.99),
}
NO_POP_KINDS = {"nav", "disclosure", "link", "tab", "menuRow", "fold", "row"}   # these fade their background


def _bezier(x1, y1, x2, y2):
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1, 1))
    return curve


from .frame_clock import ClockAnimation  # noqa: E402

HOVER_CURVE = _bezier(0, 0, 0.2, 1)   # a true ease-out: it moves from the first frame


def reduced():
    from .theme import reduces_motion
    return reduces_motion()


def room(widget):
    """(across, down): how far the control may grow past each side before something cuts it off. The grown
    face is drawn inside every parent's rectangle only, so a button at the edge of its row or card was cut
    flat there (build12: Home's red Start a world grew lopsided and spilled out of its frame)."""
    across = down = MARGIN
    rect = widget.rect()
    child, parent = widget, widget.parentWidget()
    while parent is not None and not child.isWindow():
        rect = rect.translated(child.pos())
        inner = parent.rect()
        across = min(across, rect.left() - inner.left(), inner.right() - rect.right())
        down = min(down, rect.top() - inner.top(), inner.bottom() - rect.bottom())
        child, parent = parent, parent.parentWidget()
    return max(0, across), max(0, down)


GROW_BUTTONS = False   # build13 (the owner): buttons, pills and cards don't grow on hover any more


def kind_of(widget):
    """Which family of sizes a control takes, or None when it doesn't grow.

    build13 (the owner): "this growing hover on the buttons, no: only on what folds open and on the sidebar; on
    buttons it looks odd, there it should be something else, nice, discreet, not flickering". So a button, a
    pill, an icon button or a card no longer grows: its hover is its style's own quiet tint, and a press its
    darker shade, with no change of size. Only a control that asks for it (``pop_kind``) still grows."""
    own = getattr(widget, "pop_kind", None)
    if own is not None:
        return own or None
    if not GROW_BUTTONS or not isinstance(widget, QAbstractButton):
        return None
    kind = widget.property("kind") or getattr(widget, "kind", None) or ""
    name = widget.objectName()
    if kind in NO_POP_KINDS or name in NO_POP_KINDS or widget.metaObject().className() in (
            "QCheckBox", "QRadioButton", "Toggle", "MenuRow", "NavButton", "QToolButton"):
        return None
    if kind in ("card", "tile"):
        return "card"
    if not widget.text() and (not widget.icon().isNull() or getattr(widget, "icon_name", None)):
        return "icon"
    return "button"


class PopEffect(QGraphicsEffect):
    """Paints the control scaled about its centre, from a face drawn once at the largest size it will take
    (device pixels x the pop's peak), so words and glyphs stay sharp. The face is drawn again only when the
    control itself changes (its hover colour fading, new words)."""

    def __init__(self, widget, largest=1.08):
        super().__init__(widget)
        self.scale = 1.0
        self.largest = largest
        self.face = None
        self.inside = False   # no room around it: it grows inside its own shape (its words and icon do)
        self.shape = None

    def boundingRectFor(self, rect):   # noqa: N802 - Qt's name
        return rect.adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN)

    def sourceChanged(self, _flags):   # noqa: N802
        self.face = None
        self.shape = None

    @ends_painters
    def make_face(self, area, ratio):
        size = (area.size() * ratio * self.largest).toSize()
        face = QPixmap(size)
        face.fill(Qt.GlobalColor.transparent)
        painter = QPainter(face)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(ratio * self.largest, ratio * self.largest)
        painter.translate(-area.topLeft())
        self.drawSource(painter)
        painter.end()
        # drawSource also paints the control's window background over its whole rect, so a rounded button
        # turned square while it grew (build11). Its own paint, as sourcePixmap draws it, is clear outside its
        # radius: that shape's alpha cuts the face, so every control keeps its corners at every scale.
        shape = self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates, mode=QGraphicsEffect.PixmapPadMode.NoPad)
        if not shape.isNull():
            painter = QPainter(face)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            painter.drawPixmap(face.rect(), shape)
            painter.end()
        return face

    def draw(self, painter):
        if abs(self.scale - 1.0) < 1e-4:
            self.drawSource(painter)
            return
        area = QRectF(self.sourceBoundingRect(Qt.CoordinateSystem.LogicalCoordinates))
        ratio = painter.device().devicePixelRatioF() if painter.device() is not None else 1.0
        if self.face is None or self.face_ratio != ratio:
            self.face = self.make_face(area, ratio)
            self.face_ratio = ratio
        centre = area.center()
        width, height = area.width() * self.scale, area.height() * self.scale
        target = QRectF(centre.x() - width / 2, centre.y() - height / 2, width, height)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.inside:
            painter.drawPixmap(area, self.inner(area, target, ratio), QRectF(0, 0, area.width() * ratio,
                                                                              area.height() * ratio))
        else:
            painter.drawPixmap(target, self.face, QRectF(self.face.rect()))
        painter.restore()

    @ends_painters
    def inner(self, area, target, ratio):
        """The grown face cut to the control's own shape at its resting size: nothing passes its edge."""
        if self.shape is None:
            self.shape = self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates,
                                           mode=QGraphicsEffect.PixmapPadMode.NoPad)
        picture = QPixmap((area.size() * ratio).toSize())
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.scale(ratio, ratio)
        painter.translate(-area.topLeft())
        painter.drawPixmap(target, self.face, QRectF(self.face.rect()))
        painter.resetTransform()
        if not self.shape.isNull():
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            painter.drawPixmap(picture.rect(), self.shape)
        painter.end()
        return picture

    face_ratio = 0.0


class Pop:
    """One control's grow-and-pop. Not a QObject and not an event filter of its own: the one PopGuard on the
    application hands it its control's events, so nothing is left behind when a control is deleted."""

    animation = None

    def __init__(self, widget, kind, owner=None):
        self.owner = owner if owner is not None else widget
        self.widget = widget
        self.kind = kind
        self.hover_scale, self.press_scale = SCALES[kind]
        self.peak = self.hover_scale + (self.hover_scale - 1.0) * 0.67
        self.value = 1.0
        self.hovered = False
        self.pressed = False
        self.animation = None

    # The effect exists only while the control is off its resting size.
    def effect(self, create):
        current = self.widget.graphicsEffect()
        if isinstance(current, PopEffect):
            return current
        if current is not None or not create:
            return None   # another effect (a fade) has the control: leave it alone
        effect = PopEffect(self.widget, max(self.peak, self.hover_scale))
        self.widget.setGraphicsEffect(effect)
        return effect

    inside = False

    def alive(self):
        return shiboken6.isValid(self.widget)

    def set_value(self, value):
        self.value = value
        if not self.alive():
            return
        resting = abs(value - 1.0) < 1e-4
        effect = self.effect(not resting)
        if effect is None:
            return
        if resting:
            self.widget.setGraphicsEffect(None)
            return
        effect.scale = value
        effect.inside = self.inside
        effect.update()

    def run(self, target, ms, curve, peak=None):
        if self.animation is not None:
            self.animation.stop()
            self.animation.deleteLater()
            self.animation = None
        if ms <= 0 or reduced() or not self.alive() or not self.widget.isVisible():
            self.set_value(1.0 if reduced() else target)
            return
        animation = ClockAnimation(self.owner)   # ticks at the display's refresh rate
        animation.setStartValue(float(self.value))
        if peak is not None:
            animation.setKeyValueAt(0.4, float(peak))
        animation.setEndValue(float(target))
        animation.setDuration(ms)
        animation.setEasingCurve(curve)
        animation.valueChanged.connect(lambda value: self.set_value(float(value)))
        self.animation = animation
        animation.start()

    def resting(self):
        return self.hover_scale if self.hovered else 1.0

    def handle(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.Enter:
            self.hovered = True
            # Never more than 4 px past any side, however wide the control, and never past what holds it: the
            # grown face, its pop on release included, stays whole and centred (build12).
            across, down = room(watched)
            limit = min(1.0 + 2 * across / max(1, watched.width()), 1.0 + 2 * down / max(1, watched.height()))
            wanted = SCALES[self.kind][0]
            if self.kind == "card":
                wanted = min(wanted, 1.0 + 2 * MARGIN / max(1, watched.width(), watched.height()))
            # Grown outward while at least half its growth fits around it; else inside its own shape.
            self.inside = limit < 1.0 + (wanted - 1.0) * 0.5
            self.hover_scale = wanted if self.inside else min(wanted, limit)
            self.peak = self.hover_scale + (self.hover_scale - 1.0) * 0.67   # the pop on release
            if not self.inside:
                self.peak = min(self.peak, limit)
            if watched.isEnabled() and not self.pressed:
                self.run(self.hover_scale, HOVER_IN_MS, HOVER_CURVE)
        elif kind == QEvent.Type.Leave:
            self.hovered = False
            if not self.pressed:
                self.run(1.0, HOVER_OUT_MS, HOVER_CURVE)
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            if watched.isEnabled():
                self.pressed = True
                self.run(self.press_scale, PRESS_MS, HOVER_CURVE)
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if self.pressed:
                self.pressed = False
                inside = watched.rect().contains(event.position().toPoint())
                self.hovered = inside
                self.run(self.resting(), RELEASE_MS, QEasingCurve(QEasingCurve.Type.OutQuad),
                         peak=self.peak if inside else None)
        elif kind in (QEvent.Type.Hide, QEvent.Type.EnabledChange) and (kind == QEvent.Type.Hide
                                                                       or not watched.isEnabled()):
            self.hovered = self.pressed = False
            self.run(1.0, 0, HOVER_CURVE)
        return False


WATCHED = {QEvent.Type.Enter, QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
           QEvent.Type.Hide, QEvent.Type.EnabledChange}
FIRST = {QEvent.Type.Enter, QEvent.Type.MouseButtonPress}   # what gives a control its Pop
TINT_EVENTS = {QEvent.Type.Enter, QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.EnabledChange}


TINT_MS = 120          # build13 feedback: every button's hover is a calm tint fading in and out, no scaling
TINT_KINDS = {"", "primary", "secondary", "danger", "ghost", "card", "tile", "pill"}


def tints(widget):
    """Whether ``widget`` takes the fading hover tint: a plain push button (not the sidebar, a fold header, a
    menu row or anything that fades its own background)."""
    if not isinstance(widget, QAbstractButton) or getattr(widget, "pop_kind", None):
        return False
    if widget.metaObject().className() not in ("QPushButton",):
        return False
    kind = widget.property("kind") or ""
    return kind in TINT_KINDS and widget.objectName() not in NO_POP_KINDS and not widget.property("soft")


class Tint(QWidget):
    """A see-through layer over a button that fades a white tint in on hover and out on leave in TINT_MS.
    No graphics effect and no new style: the button itself never repaints for it, only this layer does."""

    def __init__(self, button):
        super().__init__(button)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.value = 0.0
        self.animation = None
        self.radius = 10
        self.strength = 0.07

    def fade(self, target):
        button = self.parentWidget()
        self.setGeometry(button.rect())
        self.raise_()
        if self.animation is not None:
            self.animation.stop()
            self.animation.deleteLater()
            self.animation = None
        if reduced() or not button.isVisible():
            self.set_value(target)
            return
        self.show()
        animation = ClockAnimation(self)
        animation.setStartValue(float(self.value))
        animation.setEndValue(float(target))
        animation.setDuration(max(1, round(TINT_MS * abs(target - self.value))))
        animation.setEasingCurve(HOVER_CURVE)
        animation.valueChanged.connect(lambda value: self.set_value(float(value)))
        self.animation = animation
        animation.start()

    def set_value(self, value):
        self.value = value
        self.setVisible(value > 0.001)
        self.update()

    @ends_painters
    def paintEvent(self, _event):
        if self.value <= 0.001:
            return
        from PySide6.QtGui import QColor
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, round(255 * self.strength * self.value)))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.radius, self.radius)
        painter.end()


def tint_of(button, create=True):
    tint = getattr(button, "_tint", None)
    if tint is not None and shiboken6.isValid(tint):
        return tint
    if not create:
        return None
    button._tint = Tint(button)
    return button._tint


class PopGuard(QObject):
    """The application's one filter: gives every control that should grow its Pop as it is first styled, and
    hands each Pop its control's pointer events."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pops = {}

    def pop_of(self, widget):
        return self.pops.get(id(widget))

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in TINT_EVENTS and tints(watched) and kind_of(watched) is None:
            if kind == QEvent.Type.Enter and watched.isEnabled():
                tint_of(watched).fade(1.0)
            else:
                tint = tint_of(watched, create=False)
                if tint is not None:
                    tint.fade(0.0) if kind == QEvent.Type.Leave else tint.set_value(0.0)
            return False
        if kind in WATCHED:
            pop = self.pops.get(id(watched))
            if pop is None or pop.widget is not watched:
                # A control gets its Pop when the pointer first reaches it, not when it is first styled: at
                # startup that was every control of every page, before the window could show.
                if kind not in FIRST or not isinstance(watched, QWidget):
                    return False
                pop_kind = kind_of(watched)
                if pop_kind is None:
                    return False
                pop = self.adopt(watched, pop_kind)
            pop.handle(watched, event)
        return False

    def adopt(self, widget, pop_kind):
        pop = Pop(widget, pop_kind, self)
        key = id(widget)
        self.pops[key] = pop
        widget._pop = pop
        widget.destroyed.connect(lambda _obj=None, k=key: self.forget(k))
        return pop

    def forget(self, key):
        pop = self.pops.pop(key, None)
        if pop is not None and pop.animation is not None:
            pop.animation.stop()
            pop.animation.deleteLater()
            pop.animation = None


def install(app):
    if getattr(app, "_pop_guard", None) is None:
        from .app_guard import app_guard
        app._pop_guard = PopGuard(app)
        app_guard(app).add("pop", app._pop_guard)   # the app's one filter hands it its kinds of event
    return app._pop_guard
