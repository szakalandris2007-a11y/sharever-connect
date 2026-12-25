"""A mod's extra pictures in its Details sheet (23 Dec, the owner: more pictures under the logo, opened large and
stepped through more easily than on Steam).

``PreviewStrip``: a row of thumbnails in fixed 16:9 frames, so nothing moves while they load; each fades in as it
arrives. When there are more than fit, "‹ Previous" and "Next ›" slide the row sideways. ``PreviewViewer``: one
picture large over the sheet, whole and in its own shape, with Previous and Next (which wrap around), a counter
("3 / 8") and Close. Esc, Close or a press beside the picture closes it; the mouse wheel steps too, and so do
the Left and Right arrow keys: the one exception to "Connect is used with the mouse", asked for by name, for the
open viewer only. Its picture's frame has its final size and place at once, and never jumps; until the sharp
picture is there it is empty, with Connect's turning arc in the middle when that takes a moment.

Every picture comes from mod_pictures (the logos' downloader and disk cache), off the UI thread: a thumbnail is
decoded no bigger than its frame, the whole picture only in the viewer."""

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..components import Spinner, button, label, motion_ms
from .mods_parts import FadePicture
from ..painting import ends_painters

THUMB_W, THUMB_H = 128, 72   # a thumbnail's frame: 16:9, the same before and after its picture arrives
GAP = 8
HEAD_H = 28                  # the row with "Pictures" and the two buttons: the same height with or without them
SLIDE = "fade"               # the motion token the row slides with
MARGIN = 32                  # around the large picture
BROKEN = "This picture didn't load."
WHEEL_NOTCH = 120           # angleDelta of one wheel notch: one picture
FRAME_SHAPE = (16, 9)        # the large picture's frame until its real shape is known
FRAME_MOST = (1920, 1080)    # the frame in pixels at most: what Steam is asked for (mod_pictures.FULL_BOXES)
FRAME_FILL = QColor(16, 16, 20)   # the frame's own quiet dark, behind the picture and in its bars
FADE = "fade"                # the motion token the whole picture fades in with
RING = 22                    # the turning arc in the frame, as big as Update's
RING_AFTER_MS = 150          # a picture that arrives sooner never shows it
STEP_KEYS = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}   # the viewer's two keys (see PreviewViewer.eventFilter)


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


class PictureFrame(QWidget):
    """Where the large picture is: a quiet box the viewer puts in its final place at once. It never takes its
    size from what it shows. While its picture loads it is empty, with the turning arc in the middle once that
    takes longer than RING_AFTER_MS (24 Dec, the owner: no big blurry picture first, so never the thumbnail); the
    whole picture then fades in, in the middle, with bars beside it when its shape is another. A picture that
    failed says so here. Nothing is scaled while painting, only this box repaints while the picture fades, and
    only the arc's own few pixels while that turns."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("modPictureFrame")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)   # it fills itself: nothing under it repaints
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   # the viewer takes the presses
        self.full = None     # the whole picture, as big as it is drawn
        self.alpha = 1.0     # how much of it shows (the fade)
        self.fade = None
        self.note = label("", "muted", wrap=True)   # what went wrong
        self.note.setParent(self)
        self.note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.note.hide()
        self.ring = Spinner(self)
        self.ring.setFixedSize(RING, RING)
        self.ring.hide()
        self.slow = QTimer(self)   # the picture takes a moment: only then the arc
        self.slow.setSingleShot(True)
        self.slow.setInterval(RING_AFTER_MS)
        self.slow.timeout.connect(self.ring.show)

    def clear(self):
        """Empty and still: no picture, no words, and nothing moving or about to."""
        self.settle()
        if self.fade is not None:
            self.fade.stop()
        self.full = None
        self.alpha = 1.0
        self.update()

    def settle(self):
        """Nothing is waited for any more."""
        self.slow.stop()
        self.ring.hide()
        self.note.setText("")
        self.note.hide()

    def wait(self):
        """Its picture is on its way."""
        self.clear()
        self.slow.start()

    def fail(self, words):
        self.clear()
        self.note.setText(words)
        self.note.show()

    def show_full(self, pixmap, fade=False):
        self.settle()
        self.full = pixmap
        length = motion_ms(FADE) if fade and self.isVisible() else 0
        if not length:
            if self.fade is not None:
                self.fade.stop()
            self.faded()
            return
        from ..frame_clock import ClockAnimation   # the display clock, not Qt's 60 Hz animation timer
        if self.fade is None:
            self.fade = ClockAnimation(self, big=True)
            self.fade.valueChanged.connect(self.step)
            self.fade.finished.connect(self.faded)
        self.fade.stop()
        self.fade.setDuration(length)
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.alpha = 0.0
        self.fade.start()
        self.update()

    def step(self, value):
        self.alpha = float(value)
        self.update()

    def faded(self):
        self.alpha = 1.0
        self.update()

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.ring.move((self.width() - RING) // 2, (self.height() - RING) // 2)
        self.note.setGeometry(self.rect())

    def hideEvent(self, event):   # noqa: N802
        super().hideEvent(event)
        if self.fade is not None and self.fade.state() == self.fade.State.Running:
            self.fade.stop()   # nobody sees it: the picture is simply there when the frame is shown again
            self.faded()

    def place(self, pixmap):
        """Where ``pixmap`` is drawn: at its own size, in the middle."""
        ratio = pixmap.devicePixelRatio() or 1.0
        wide, high = round(pixmap.width() / ratio), round(pixmap.height() / ratio)
        return QRect((self.width() - wide) // 2, (self.height() - high) // 2, wide, high)

    def full_rect(self):
        return self.place(self.full) if self.full is not None else QRect()

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        painter = QPainter(self)
        painter.fillRect(event.rect(), FRAME_FILL)
        if self.full is not None:
            painter.setOpacity(self.alpha)
            painter.drawPixmap(self.place(self.full).topLeft(), self.full)
        painter.end()


class PreviewViewer(QWidget):
    """One of a mod's pictures large, over ``parent`` (the sheet's layer), in the dialogs' dark.

    The picture's frame has its final size and place at once (23 Dec, build 26: the thumbnail showed stretched,
    then the sharp picture replaced it smaller): fitted to the window in the picture's shape when the server sent
    its size, 16:9 until then, and the same before and after the picture arrives. The whole picture is made as
    big as that frame off the UI thread; one of another shape gets bars inside the frame. The pictures before and
    after the one on show are fetched ahead (mod_pictures keeps the viewer's last three), so a step shows at
    once.

    Keys: Esc closes, and the Left and Right arrow keys step (the owner, 23 Dec: asked for by name; the one
    exception to "no keyboard navigation", for this viewer only). The viewer takes the arrows only while it is
    open, and the sheet under it never sees them."""

    closed = Signal()

    def __init__(self, parent, mod_id, previews, pictures, index=0):
        super().__init__(parent)
        self.mod_id, self.previews, self.pictures = str(mod_id), tuple(previews), pictures
        self.index = max(0, min(len(self.previews) - 1, int(index)))
        self.pixmap = None           # the large picture, already as big as it is drawn
        self.closing = False
        self.turned = 0              # wheel turn not yet worth a picture (a touchpad's small steps add up)
        self.setObjectName("modPictureViewer")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.again = QTimer(self)    # the window changed size: the picture once more, at that size
        self.again.setSingleShot(True)
        self.again.setInterval(150)
        self.again.timeout.connect(self.show_current)
        self.frame = PictureFrame(self)   # under the rows of buttons, and never in their layout
        self.note = self.frame.note       # its words when the picture on show failed
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 16, 20, 16)
        column.setSpacing(0)
        top = self.top_row = QHBoxLayout()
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
        self.place_frame()
        self.show()
        self.raise_()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)   # the arrow keys, while the viewer is open (see eventFilter)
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

    def neighbours(self):
        """The pictures one step away, the next one first; none twice, never the one on show."""
        count = len(self.previews)
        near = []
        for index in ((self.index + 1) % count, (self.index - 1) % count) if count > 1 else ():
            if index != self.index and index not in near:
                near.append(index)
        return near

    # Where it is --------------------------------------------------------------------------------------------
    def box(self):
        """Where the picture may be: the layer without the rows of buttons and a margin."""
        self.layout().activate()
        top = self.top_row.geometry().bottom() + 12
        bottom = self.foot_row.geometry().top() - 12
        area = QRect(MARGIN, top, self.width() - 2 * MARGIN, bottom - top)
        return area if area.width() > 0 and area.height() > 0 else QRect(0, 0, max(1, self.width()),
                                                                         max(1, self.height()))

    def shape(self, index):
        """The shape of picture ``index``'s frame: its own when the server sent its size, else 16:9."""
        preview = self.previews[index] if 0 <= index < len(self.previews) else None
        wide, high = getattr(preview, "width", None), getattr(preview, "height", None)
        if type(wide) is int and type(high) is int and wide > 0 and high > 0:
            return QSize(wide, high)
        return QSize(*FRAME_SHAPE)

    def frame_rect(self, index=None):
        """The frame of picture ``index`` (left out: the one on show): its shape, as large as ``box`` takes (and never more pixels than
        Steam is asked for), in the middle. It depends on the window and on what the server said only, never on
        what has loaded."""
        area = self.box()
        ratio = self.devicePixelRatioF() or 1.0
        most = QSize(max(1, int(FRAME_MOST[0] / ratio)), max(1, int(FRAME_MOST[1] / ratio)))
        size = self.shape(self.index if index is None else index).scaled(area.size().boundedTo(most), Qt.AspectRatioMode.KeepAspectRatio)
        size = QSize(max(1, size.width()), max(1, size.height()))
        return QRect(area.x() + (area.width() - size.width()) // 2, area.y() + (area.height() - size.height()) // 2,
                     size.width(), size.height())

    def place_frame(self):
        where = self.frame_rect()
        if self.frame.geometry() != where:
            self.frame.setGeometry(where)
        return where

    def picture_rect(self):
        """Where the picture is drawn: whole and in its own shape in the middle of its frame; the frame itself
        until it is there."""
        frame = self.frame.geometry()
        if self.pixmap is None or self.frame.full is None:
            return frame
        return self.frame.full_rect().translated(frame.topLeft()).intersected(frame)

    # Its pictures -------------------------------------------------------------------------------------------
    def show_current(self):
        if self.closing or not self.previews:
            return
        index, count = self.index, len(self.previews)
        self.counter.setText(f"{index + 1} / {count}")
        self.setAccessibleName(f"Picture {index + 1} of {count}")
        where = self.place_frame()
        size, ratio = (where.width(), where.height()), self.devicePixelRatioF() or 1.0
        pictures = self.pictures
        held = self.pixmap = self.held(index, size, ratio)
        if held is not None:
            self.frame.show_full(held)   # in memory (fetched ahead, or seen a moment ago): at once
        else:
            self.frame.wait()
            self.want(index, size, ratio)
        if pictures is not None:
            for near in self.neighbours():   # the next and the previous one, ahead: a step shows at once
                there = self.frame_rect(near)    # its own shape's frame: that is the size it is shown at
                self.want(near, (there.width(), there.height()), ratio)
            self.held(index, size, ratio)    # the one on show is the last used: the store drops it last

    def held(self, index, size, ratio):
        pictures = self.pictures
        if pictures is None:
            return None
        held = pictures.preview_cached(self.mod_id, self.previews[index].url, size[0], size[1], ratio, fit=True,
                                       grow=True)
        return held if isinstance(held, QPixmap) and not held.isNull() else None

    def want(self, index, size, ratio):
        """Ask for picture ``index`` as big as the frame, off the UI thread; one in memory is not asked for."""
        if self.pictures is None or self.held(index, size, ratio) is not None:
            return
        self.pictures.want_preview(self, self.mod_id, self.previews[index].url, size[0], size[1], ratio,
                                   lambda pixmap, at=(index, size): self.arrived(at, pixmap), fit=True, grow=True)

    def now(self, at):
        """True when ``at`` (index, frame size) is still the picture on show, at the size it is shown."""
        index, size = at
        frame = self.frame.size()
        return not self.closing and index == self.index and size == (frame.width(), frame.height())

    def arrived(self, at, pixmap):
        index, size = at
        if self.closing:
            return
        if not self.now(at):
            # another picture is shown by now, or the window has another size; one fetched ahead is in the
            # store, and the one on show stays its last used
            frame = self.frame.size()
            self.held(self.index, (frame.width(), frame.height()), self.devicePixelRatioF() or 1.0)
            return
        if self.pixmap is not None:
            return
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            self.pixmap = pixmap
            self.frame.show_full(pixmap, fade=True)   # in the same frame: nothing moves
        else:
            self.frame.fail(BROKEN)   # stepping here again asks again

    # Closing ------------------------------------------------------------------------------------------------
    def close_viewer(self):
        if self.closing:
            return True
        self.closing = True
        self.again.stop()
        self.frame.clear()   # nothing turns, fades or waits any more
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)   # closed: the arrow keys are nobody's again
        self.hide()
        self.closed.emit()
        self.deleteLater()
        return True

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(8, 8, 10, 235))
        painter.end()

    def mousePressEvent(self, event):   # noqa: N802
        event.accept()
        if event.button() == Qt.MouseButton.LeftButton and not self.frame.geometry().contains(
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

    # Keys ---------------------------------------------------------------------------------------------------
    def takes_keys(self, watched):
        """True while this viewer is open and ``watched`` is a widget of its window, with no dialog over it."""
        return (not self.closing and self.isVisible() and isinstance(watched, QWidget)
                and watched.window() is self.window() and QApplication.activeModalWidget() is None)

    def eventFilter(self, watched, event):   # noqa: N802
        """Left and Right step through the pictures: the one deliberate exception to Connect's "typing, Enter,
        Esc and Ctrl+K only" (the owner asked for it, for this viewer). Watched on the application only between
        opening and closing, and taken here whatever has the focus, so the sheet under the viewer never gets
        them. Every other key goes on as before."""
        if event.type() == QEvent.Type.KeyPress and self.takes_keys(watched):
            way = STEP_KEYS.get(event.key())
            if way and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
                if len(self.previews) > 1:
                    self.go(self.index + way)
                return True
        return False

    def keyPressEvent(self, event):   # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.close_viewer()
            return
        event.ignore()

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if not self.closing and event.oldSize().isValid() and event.oldSize() != event.size():
            self.place_frame()   # its place in the new window at once; its pictures at that size in a moment
            self.again.start()


__all__ = ["PictureFrame", "PreviewStrip", "PreviewViewer", "THUMB_H", "THUMB_W", "Thumb"]
