"""A mod's extra pictures in its Details sheet (23 Dec, the owner: more pictures under the logo, opened large and
stepped through more easily than on Steam).

``PreviewStrip``: a row of thumbnails in fixed 16:9 frames, so nothing moves while they load; each fades in as it
arrives. When there are more than fit, "‹ Previous" and "Next ›" slide the row sideways. ``PreviewViewer``: one
picture large over the sheet, whole and in its own shape, with Previous and Next (which wrap around), a counter
("3 / 8") and Close. Esc, Close or a press beside the picture closes it; the mouse wheel steps too. No arrow keys:
Connect is used with the mouse.

Every picture comes from mod_pictures (the logos' downloader and disk cache), off the UI thread: a thumbnail is
decoded no bigger than its frame, the whole picture only in the viewer."""

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..components import button, label, motion_ms, set_shown
from .mods_parts import FadePicture
from ..painting import ends_painters

THUMB_W, THUMB_H = 128, 72   # a thumbnail's frame: 16:9, the same before and after its picture arrives
GAP = 8
HEAD_H = 28                  # the row with "Pictures" and the two buttons: the same height with or without them
SLIDE = "fade"               # the motion token the row slides with
MARGIN = 32                  # around the large picture
BROKEN = "This picture didn't load."
WHEEL_NOTCH = 120           # angleDelta of one wheel notch: one picture


def small_button(words, action):
    control = button(words, action, "ghost")
    control.setProperty("scale", "small")
    control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    control.setAutoDefault(False)
    return control


class Thumb(FadePicture):
    """One thumbnail: a fixed 16:9 frame, quiet until its picture fades in; a press opens it large."""

    pressed = Signal(int)

    def __init__(self, index, count):
        super().__init__()
        self.index = index
        self.has_picture = False
        self.setObjectName("modPicture")
        self.setProperty("big", True)   # the quiet rounded frame a picture waits in
        self.setFixedSize(THUMB_W, THUMB_H)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"Open picture {index + 1} of {count}")

    def show_picture(self, pixmap, fade=False):
        if not isinstance(pixmap, QPixmap) or pixmap.isNull():
            return
        self.set_picture(pixmap, fade)
        self.has_picture = True

    def mousePressEvent(self, event):   # noqa: N802
        event.accept()   # the release that follows is this frame's

    def mouseReleaseEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            event.accept()
            self.pressed.emit(self.index)
            return
        super().mouseReleaseEvent(event)


class PreviewStrip(QWidget):
    """The thumbnails of ``previews`` (workshop_search.Preview) for mod ``mod_id``. ``opened(index)`` when one
    is pressed. Its height never changes."""

    opened = Signal(int)

    def __init__(self, mod_id, previews, pictures):
        super().__init__()
        self.mod_id, self.previews, self.pictures = str(mod_id), tuple(previews), pictures
        self.offset = 0
        self.slide = None
        self.setObjectName("modPreviews")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(GAP)
        head = QWidget()
        head.setFixedHeight(HEAD_H)
        top = QHBoxLayout(head)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)
        self.title = label("PICTURES", "eyebrow")
        top.addWidget(self.title, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch()
        self.previous_button = small_button("‹ Previous", lambda: self.step(-1))
        self.previous_button.setAccessibleName("Previous pictures")
        self.next_button = small_button("Next ›", lambda: self.step(1))
        self.next_button.setAccessibleName("Next pictures")
        top.addWidget(self.previous_button, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.next_button, 0, Qt.AlignmentFlag.AlignVCenter)
        column.addWidget(head)
        self.window_ = QWidget()   # what is seen of the row: the rest is cut at its edges
        self.window_.setFixedHeight(THUMB_H)
        self.window_.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        column.addWidget(self.window_)
        self.row = QWidget(self.window_)
        count = len(self.previews)
        self.row.setFixedSize(count * THUMB_W + max(0, count - 1) * GAP, THUMB_H)
        self.thumbs = []
        for index in range(count):
            thumb = Thumb(index, count)
            thumb.setParent(self.row)
            thumb.move(index * (THUMB_W + GAP), 0)
            thumb.pressed.connect(self.opened)
            self.thumbs.append(thumb)
        self.setFixedHeight(HEAD_H + GAP + THUMB_H)
        self.fit_buttons()
        self.load()

    def sizeHint(self):   # noqa: N802
        return QSize(3 * THUMB_W + 2 * GAP, HEAD_H + GAP + THUMB_H)

    def minimumSizeHint(self):   # noqa: N802
        return QSize(THUMB_W, HEAD_H + GAP + THUMB_H)

    # Pictures -----------------------------------------------------------------------------------------------
    def load(self):
        pictures = self.pictures
        if pictures is None:
            return
        ratio = self.devicePixelRatioF()
        for thumb, preview in zip(self.thumbs, self.previews):
            if thumb.has_picture:
                continue
            held = pictures.preview_cached(self.mod_id, preview.url, THUMB_W, THUMB_H, ratio)
            if isinstance(held, QPixmap):
                thumb.show_picture(held)
                continue
            pictures.want_preview(self, self.mod_id, preview.url, THUMB_W, THUMB_H, ratio,
                                  lambda pixmap, thumb=thumb: self.arrived(thumb, pixmap))

    def arrived(self, thumb, pixmap):
        import shiboken6
        if shiboken6.isValid(thumb) and not thumb.has_picture:
            thumb.show_picture(pixmap, fade=True)

    def thumb_pixmap(self, index):
        thumb = self.thumbs[index] if 0 <= index < len(self.thumbs) else None
        return thumb.pixmap() if thumb is not None and thumb.has_picture else None

    # Sideways -----------------------------------------------------------------------------------------------
    def furthest(self):
        return max(0, self.row.width() - self.window_.width())

    def overflows(self):
        return self.furthest() > 0

    def fit_buttons(self):
        more = self.overflows()
        self.previous_button.setVisible(more)
        self.next_button.setVisible(more)
        self.previous_button.setEnabled(more and self.offset > 0)
        self.next_button.setEnabled(more and self.offset < self.furthest())

    def step(self, direction):
        """Slide by as many whole thumbnails as fit, never past either end."""
        whole = max(1, (self.window_.width() + GAP) // (THUMB_W + GAP)) * (THUMB_W + GAP)
        self.scroll_to(self.offset + direction * whole)

    def scroll_to(self, offset):
        offset = max(0, min(self.furthest(), int(offset)))
        start, self.offset = -self.row.x(), offset
        self.fit_buttons()
        length = motion_ms(SLIDE) if self.isVisible() else 0
        if not length or start == offset:
            if self.slide is not None:
                self.slide.stop()
            self.row.move(-offset, 0)
            return
        from ..frame_clock import ClockAnimation   # the display clock, not Qt's 60 Hz animation timer
        from ..theme import soft_ease
        if self.slide is None:
            self.slide = ClockAnimation(self)
            self.slide.setEasingCurve(soft_ease())
            self.slide.valueChanged.connect(lambda value: self.row.move(-round(float(value)), 0))
        self.slide.stop()
        self.slide.setDuration(length)
        self.slide.setStartValue(float(start))
        self.slide.setEndValue(float(offset))
        self.slide.start()

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if self.offset > self.furthest():
            self.offset = self.furthest()
            if self.slide is not None:
                self.slide.stop()
            self.row.move(-self.offset, 0)
        self.fit_buttons()


class PreviewViewer(QWidget):
    """One of a mod's pictures large, over ``parent`` (the sheet's layer), in the dialogs' dark. ``thumb(index)``
    gives the strip's small pixmap to show until the large one is there."""

    closed = Signal()

    def __init__(self, parent, mod_id, previews, pictures, index=0, thumb=None):
        super().__init__(parent)
        self.mod_id, self.previews, self.pictures = str(mod_id), tuple(previews), pictures
        self.thumb = thumb or (lambda _index: None)
        self.index = max(0, min(len(self.previews) - 1, int(index)))
        self.pixmap = None           # the large picture, already as big as it is drawn
        self.small = None            # the strip's thumbnail, shown until then
        self.closing = False
        self.turned = 0              # wheel turn not yet worth a picture (a touchpad's small steps add up)
        self.setObjectName("modPictureViewer")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.again = QTimer(self)    # the window changed size: the picture once more, at that size
        self.again.setSingleShot(True)
        self.again.setInterval(150)
        self.again.timeout.connect(self.show_current)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 16, 20, 16)
        column.setSpacing(0)
        top = self.top_row = QHBoxLayout()
        self.note = label("", "small")
        top.addWidget(self.note, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch()
        self.close_button = button("Close", self.close_viewer, "ghost", "Close")
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_button.setAutoDefault(False)
        top.addWidget(self.close_button)
        column.addLayout(top)
        column.addStretch(1)
        foot = self.foot_row = QHBoxLayout()
        foot.setSpacing(12)
        foot.addStretch()
        self.previous_button = button("‹ Previous", self.previous, "secondary")
        self.next_button = button("Next ›", self.next, "secondary")
        self.previous_button.setAccessibleName("Previous picture")
        self.next_button.setAccessibleName("Next picture")
        self.counter = label("", "row-title")
        self.counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.counter.setMinimumWidth(64)
        for control in (self.previous_button, self.next_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.setAutoDefault(False)
            control.setVisible(len(self.previews) > 1)
        foot.addWidget(self.previous_button)
        foot.addWidget(self.counter, 0, Qt.AlignmentFlag.AlignVCenter)
        foot.addWidget(self.next_button)
        foot.addStretch()
        column.addLayout(foot)
        self.setGeometry(parent.rect())
        self.layout().activate()   # the rows have their places before the picture's room is measured
        self.show()
        self.raise_()
        self.show_current()

    # Which picture ------------------------------------------------------------------------------------------
    def next(self):
        self.go(self.index + 1)

    def previous(self):
        self.go(self.index - 1)

    def go(self, index):
        if not self.previews:
            return
        self.index = index % len(self.previews)   # past the last is the first again, and the other way
        self.show_current()

    def box(self):
        """Where the picture may be: the layer without the rows of buttons and a margin."""
        self.layout().activate()
        top = self.top_row.geometry().bottom() + 12
        bottom = self.foot_row.geometry().top() - 12
        area = QRect(MARGIN, top, self.width() - 2 * MARGIN, bottom - top)
        return area if area.width() > 0 and area.height() > 0 else QRect(0, 0, max(1, self.width()),
                                                                         max(1, self.height()))

    def picture_rect(self):
        """Where the picture is drawn: whole, in its own shape, in the middle of ``box``."""
        shown = self.pixmap if self.pixmap is not None else self.small
        area = self.box()
        if shown is None or shown.isNull():
            return QRect()
        ratio = shown.devicePixelRatio() or 1.0
        size = QSize(round(shown.width() / ratio), round(shown.height() / ratio))
        if shown is self.small or size.width() > area.width() or size.height() > area.height():
            size = size.scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRect(area.x() + (area.width() - size.width()) // 2, area.y() + (area.height() - size.height()) // 2,
                     size.width(), size.height())

    def show_current(self):
        if self.closing or not self.previews:
            return
        index, count = self.index, len(self.previews)
        self.counter.setText(f"{index + 1} / {count}")
        self.setAccessibleName(f"Picture {index + 1} of {count}")
        self.note.setText("")
        small = self.thumb(index)
        self.small = small if isinstance(small, QPixmap) and not small.isNull() else None
        self.pixmap = None
        pictures, area, ratio = self.pictures, self.box(), self.devicePixelRatioF()
        if pictures is not None:
            url = self.previews[index].url
            held = pictures.preview_cached(self.mod_id, url, area.width(), area.height(), ratio, fit=True)
            if isinstance(held, QPixmap):
                self.pixmap = held
            else:
                size = (area.width(), area.height())
                pictures.want_preview(self, self.mod_id, url, size[0], size[1], ratio,
                                      lambda pixmap, at=(index, size): self.arrived(at, pixmap), fit=True)
        self.update()

    def arrived(self, at, pixmap):
        index, size = at
        area = self.box()
        if self.closing or index != self.index or size != (area.width(), area.height()):
            return   # another picture is shown by now, or the window has another size
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            self.pixmap = pixmap
        else:
            self.note.setText(BROKEN)
        self.update()

    # Closing ------------------------------------------------------------------------------------------------
    def close_viewer(self):
        if self.closing:
            return True
        self.closing = True
        self.again.stop()
        self.hide()
        self.closed.emit()
        self.deleteLater()
        return True

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(8, 8, 10, 235))
        shown = self.pixmap if self.pixmap is not None else self.small
        if shown is None or shown.isNull():
            return
        where = self.picture_rect()
        ratio = shown.devicePixelRatio() or 1.0
        if QSize(round(shown.width() / ratio), round(shown.height() / ratio)) != where.size():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(QRectF(where), shown, QRectF(shown.rect()))

    def mousePressEvent(self, event):   # noqa: N802
        event.accept()
        if event.button() == Qt.MouseButton.LeftButton and not self.picture_rect().contains(
                event.position().toPoint()):
            self.close_viewer()   # a press beside the picture

    def mouseReleaseEvent(self, event):   # noqa: N802
        event.accept()   # never the sheet's under it

    def wheelEvent(self, event):   # noqa: N802
        event.accept()   # the sheet under it doesn't scroll
        turned = event.angleDelta().y() or event.angleDelta().x()
        if not turned or len(self.previews) < 2:
            self.turned = 0
            return
        if (turned < 0) != (self.turned < 0):
            self.turned = 0   # the other way: what was left of the last turn doesn't count against it
        self.turned += turned
        # One picture per wheel notch (120): a touchpad sends many small turns, which add up to a notch
        steps = int(abs(self.turned) // WHEEL_NOTCH)
        if steps:
            way = 1 if self.turned < 0 else -1   # down: the next picture
            self.turned += way * steps * WHEEL_NOTCH   # what is left counts towards the next notch
            self.go(self.index + way * steps)

    def keyPressEvent(self, event):   # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.close_viewer()
            return
        event.ignore()

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if not self.closing and event.oldSize().isValid() and event.oldSize() != event.size():
            self.again.start()


__all__ = ["PreviewStrip", "PreviewViewer", "THUMB_H", "THUMB_W", "Thumb"]
