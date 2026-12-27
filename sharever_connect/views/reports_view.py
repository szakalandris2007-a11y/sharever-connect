"""Report a problem, in Connect (build13 plan, step 6; hidden behind SHAREVER_REPORTS=1).

ReportComposer: what happened, up to five pictures (drop, paste, a file, or a picture of Connect's own window; F8
brings one along, quick_report) and technical details, on by default, with a look at exactly what goes. A picture
alone shows big, so it can be read before it is sent; a click shows any of them larger. Any picture will do (0.5.8,
own_pictures): a file is opened and every picture is made ready to send off the UI thread, one after the other; Send
waits for them.
ReportsList: My reports, and for an admin every player's reports. Esc or Close leaves at any step, and nothing
is sent until Send is pressed."""

import dataclasses
import time
from collections import deque

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QGuiApplication, QImage, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QVBoxLayout, QWidget)

from .. import own_pictures, reports
from ..quick_report import picture_of
from ..components import MEDIUM, COLORS, Dialog, Pill, button, divider, icon, label
from ..painting import ends_painters
from ..plain_buttons import QCheckBox, QPushButton

TITLE = "Report a problem"
INTRO = "Say what went wrong. Pictures help a lot."
DISCORD_LINE = "For quicker help, message me on Discord."   # on every report (the owner, 20 Dec)
WHAT_HINT = "What happened?"   # 21 Dec, less text: one field, a picture zone, Discord alone
EXPECTED_HINT = "What did you expect to happen? (optional)"
DIAGNOSTICS = "Add technical details"
DIAGNOSTICS_TIP = ("On by default. Passwords, keys, e-mail and IP addresses and Steam IDs are removed first.")
PREVIEW = "See what’s in it"
PICTURES_LINE = "Drop pictures here, paste one, or choose some · up to 5"   # the zone's tooltip
ADD_PICTURES = "Add pictures"
UP_TO = "up to 5"
ADDING = "Adding…"         # after ADDING_MS: most pictures are there sooner
ADDING_MS = 250
TOO_MANY = "A report takes up to 5 pictures."
NOT_ADDED = "This picture couldn’t be added. Try again."
ADD_WORDS = f"<b>{ADD_PICTURES}</b> · {UP_TO}"
THUMB = 72
BIG = (330, 206)         # the only picture
BIG_LOW = (250, 156)     # and in a low window
REMOVE_SIZE = 22
SENT_TITLE = "Thanks, it’s on its way"
SAVED_TITLE = "Saved on this PC"
SAVED_LINE = "Reports can't be sent from Connect yet, so this one waits here under My reports."
MY_REPORTS = "My reports"
EVERYONE = "Reports from everyone"
NONE_YET = "No reports yet."


def png_bytes(image):
    """A QImage or QPixmap as bytes a report takes (empty when it can't be). Blocking."""
    if isinstance(image, QPixmap):
        image = image.toImage()
    try:
        return own_pictures.for_report(image, reports.MAX_IMAGE_BYTES)[1]
    except ValueError:
        return b""


def picture_files(mime):
    """The files among what was dropped or pasted that look like pictures."""
    paths = [url.toLocalFile() for url in mime.urls()]
    return [path for path in paths if path.lower().endswith(own_pictures.LOOKS_LIKE)]


def shrunk(image, width, height):
    """``image`` inside ``width`` x ``height``, smooth, in a few milliseconds from a 4K one too."""
    keep = Qt.AspectRatioMode.KeepAspectRatio
    if image.width() > 3 * width or image.height() > 3 * height:
        image = image.scaled(3 * width, 3 * height, keep, Qt.TransformationMode.FastTransformation)
    return image.scaled(width, height, keep, Qt.TransformationMode.SmoothTransformation)


@ends_painters
def rounded(pixmap, radius, ratio):
    """``pixmap`` with round corners, for a screen of ``ratio``."""
    if pixmap.isNull():
        return pixmap
    made = QPixmap(pixmap.size())
    made.fill(Qt.GlobalColor.transparent)
    painter = QPainter(made)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QBrush(pixmap))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(made.rect(), radius, radius)
    painter.end()
    made.setDevicePixelRatio(ratio)
    return made


class Thumb(QWidget):
    """A picture in the report, with a round × on its corner that takes it out (21 Dec, the owner: it could only
    be taken out from the preview). Going, it narrows away and the pictures after it slide into its place. A click
    shows it larger."""

    def __init__(self, image, data, remove, look=None):
        """``data``: the bytes to send, None until they are made."""
        super().__init__()
        self.image = image
        self.data = data
        self.look = look
        self.going = False
        self.picture = QLabel(self)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Show this picture larger")
        # the drawn x, not the letter "×": a letter sits on its line, 2 px under the round button's middle
        self.remove = QPushButton(self)
        self.remove.setIcon(icon("Close", "#FFFFFF", 10))
        self.remove.setIconSize(QSize(10, 10))
        self.remove.setObjectName("thumbRemove")
        self.remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.remove.setToolTip("Remove")
        self.remove.setAccessibleName("Remove this picture")
        self.remove.setFixedSize(REMOVE_SIZE, REMOVE_SIZE)
        self.remove.setStyleSheet(
            f"QPushButton#thumbRemove {{ background: rgba(6, 6, 8, 210); color: #FFFFFF; border: 1px solid "
            f"rgba(255, 255, 255, 60); border-radius: {REMOVE_SIZE // 2}px; padding: 0; min-height: 0; "
            f"font-size: 14px; font-weight: 600; }}"
            f"QPushButton#thumbRemove:hover {{ background: {COLORS['accentAction']}; }}")
        self.remove.clicked.connect(lambda: remove(self))
        self.remove.raise_()
        self.fit(THUMB, THUMB)

    def fit(self, width, height, alone=False):
        """The whole picture in ``width`` x ``height``, sharp on every screen. ``alone``: no wider than itself."""
        if alone and not self.image.isNull():
            size = self.image.size().scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio)
            width, height = max(THUMB, size.width()), max(THUMB, size.height())
        if self.size() == QSize(width, height):
            return
        ratio = self.devicePixelRatioF()
        shown = QPixmap.fromImage(shrunk(self.image, round(width * ratio), round(height * ratio)))
        shown.setDevicePixelRatio(1.0)
        self.picture.setPixmap(rounded(shown, 8 * ratio, ratio))
        self.picture.setGeometry(0, 0, width, height)
        self.setFixedSize(width, height)
        self.remove.move(width - REMOVE_SIZE - 4, 4)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.look is not None and not self.going \
                and self.rect().contains(event.position().toPoint()):
            self.look(self.image)
            return
        super().mouseReleaseEvent(event)

    def go(self, done):
        """Narrow away (the pictures after it slide over), then ``done``."""
        if self.going:
            return
        self.going = True
        self.remove.hide()
        from ..theme import Tween
        self.width_tween = Tween(self, float(self.width()), "press")
        self.width_tween.changed.connect(lambda value: self.setFixedWidth(max(0, round(value))))
        self.width_tween.finished.connect(done)
        self.width_tween.to(0.0, animate=self.isVisible())


class DropZone(QFrame):
    """The dashed "Add pictures · up to 5" place: a click picks pictures; a drop or Ctrl+V works on the whole
    form. ``compact`` is the "+ 3 more" tile at the end of the pictures."""

    def __init__(self, choose, compact=False):
        super().__init__()
        self.choose = choose
        self.setObjectName("dropZone")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(PICTURES_LINE)
        self.setAccessibleName("Add pictures, up to 5")
        self.setStyleSheet(f"QFrame#dropZone {{ border: 1px dashed {COLORS['muted']}; border-radius: 10px; "
                           f"background: transparent; }} QFrame#dropZone:hover {{ border-color: {COLORS['text']}; }}")
        from ..components import icon
        if compact:
            self.setFixedSize(THUMB + 40, THUMB)
            row = QHBoxLayout(self)
            row.setContentsMargins(8, 0, 8, 0)
            self.words = label("", "small")
            self.words.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(self.words, 1)
            return
        self.setMinimumHeight(88)
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 12, 12, 12)
        column.setSpacing(6)
        picture = QLabel()
        picture.setPixmap(icon("image", "muted", 22).pixmap(22, 22))
        picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(picture)
        self.words = label(ADD_WORDS, "small")
        self.words.setTextFormat(Qt.TextFormat.RichText)
        self.words.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.words)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.choose()
            return
        super().mouseReleaseEvent(event)


class WhatField(QPlainTextEdit):
    """The words. A picture pasted or dropped here goes into the report: the field took it for itself and showed
    nothing, or the file's whole path as text (0.5.8)."""

    def __init__(self, take):
        super().__init__()
        self.take = take

    @staticmethod
    def is_picture(source):
        if source.hasUrls() and any(url.isLocalFile() for url in source.urls()):
            return True      # a file never becomes its path; one that is no picture is passed over
        return source.hasImage() and not source.hasFormat("text/plain")   # a table's cells bring a picture as well

    def canInsertFromMimeData(self, source):
        if self.is_picture(source):
            return source.hasImage() or bool(picture_files(source))
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if self.is_picture(source):
            self.take(source)
            return
        super().insertFromMimeData(source)


class ReportComposer(Dialog):
    WIDTH = MEDIUM

    def __init__(self, parent, model, diagnostics_text=None, window=None, run=None, picture=None, later=None):
        """``run(work, done)``: how Send reaches sharever.app off the UI thread (None: here, for tests and
        for a report kept on this PC). ``picture``: one to start with (F8's when it opened the report).
        ``later``: background.read_later, which opens the pictures off the UI thread (None: here, for tests)."""
        super().__init__(parent, TITLE, "", confirm="Send", cancel="Cancel", header_icon="bug")
        self.model = model
        self.run = run
        self.sending = False
        self.waiting = False     # Send was pressed while pictures were still being made ready
        self.later = later
        self.jobs = deque()      # (work, done) of the pictures, one after the other
        self.job = None
        self.pictures = []       # the Thumbs, in order
        self.opening = 0         # files with no Thumb yet
        self.adding = False      # and they take their time: "Adding…"
        self.slow = QTimer(self, singleShot=True, interval=ADDING_MS)
        self.slow.timeout.connect(self.say_adding)
        self.finished.connect(self.leave)
        self.window_ = window
        self.diagnostics_text = diagnostics_text or (lambda: "")
        self.draft = reports.Draft()
        self.result = None
        self.setAcceptDrops(True)
        from .support import discord_button
        # Discord alone on the left of Cancel and Send; its tooltip says it copies the name.
        self.discord = discord_button(self, words="Discord")
        self.discord.setProperty("scale", "large")
        self.actions.insertWidget(0, self.discord)
        self.what = WhatField(self.take)
        self.what.setPlaceholderText(WHAT_HINT)
        self.what.setFixedHeight(112)
        self.what.setAccessibleName("What happened")
        self.what.textChanged.connect(self.update_send)
        self.body.addWidget(self.what)
        self.zone = DropZone(self.choose_file)
        self.add_file = self.zone   # the zone is the "add a picture" control
        self.body.addWidget(self.zone)
        self.thumb_row = QWidget()
        self.thumbs = QHBoxLayout(self.thumb_row)
        self.thumbs.setContentsMargins(0, 0, 0, 0)
        self.thumbs.setSpacing(10)
        self.more = DropZone(self.choose_file, compact=True)
        self.thumbs.addWidget(self.more)
        self.thumbs.addStretch(1)
        self.thumb_row.hide()
        self.body.addWidget(self.thumb_row)
        tick = QHBoxLayout()
        self.attach = QCheckBox(DIAGNOSTICS)
        self.attach.setChecked(True)
        self.attach.setToolTip(DIAGNOSTICS_TIP)
        tick.addWidget(self.attach)
        self.preview_button = button(PREVIEW, self.toggle_preview, "link")
        tick.addWidget(self.preview_button)
        tick.addStretch(1)
        self.add_window = button("Add a picture of Connect", self.grab_window, "secondary", "image")
        self.add_window.setToolTip("A picture of Connect's own window only, never your screen")
        tick.addWidget(self.add_window)
        self.body.addLayout(tick)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFixedHeight(140)
        self.preview.setAccessibleName("What the diagnostics contain")
        self.preview.hide()
        self.body.addWidget(self.preview)
        self.error = label("", "small", wrap=True)
        self.error.setProperty("role", "error")
        self.error.hide()
        self.body.addWidget(self.error)
        self.confirm_button.clicked.disconnect()
        self.confirm_button.clicked.connect(self.send)
        self.update_send()
        if picture is None:
            picture = getattr(getattr(getattr(window, "keys", None), "quick_report", None), "picture", None)
        if picture is not None:
            self.add_shot(picture)

    # Pictures ------------------------------------------------------------------------------------
    def room_left(self):
        return reports.MAX_IMAGES - len(self.pictures) - self.opening

    def has_room(self):
        """Whether one more picture fits; says so when it doesn't. Nothing changes while a report is on its way."""
        if self.sending or self.waiting:
            return False
        if self.room_left() < 1:
            self.show_error(TOO_MANY)
            return False
        return True

    def add_picture(self, data):
        """A picture that is ready to send."""
        self.error.hide()
        if not self.has_room():
            return False
        if not reports.image_ok(data):
            self.show_error(NOT_ADDED)
            return False
        self.place(QImage.fromData(data), data)
        return True

    def add_shot(self, image):
        """A picture from memory (Connect's window, the clipboard): in its place at once, its bytes later."""
        self.error.hide()
        if isinstance(image, QPixmap):
            image = image.toImage()
        if not self.has_room():
            return False
        if image.isNull():
            self.show_error(NOT_ADDED)
            return False
        self.make_ready(self.place(image, None), image, NOT_ADDED)
        return True

    def add_files(self, paths):
        """Picture files, opened one after the other; the good ones come in, for the others the reason is said."""
        self.error.hide()
        for path in paths:
            if not self.has_room():
                break
            self.opening += 1
            self.prepare(lambda path=path: own_pictures.plain(own_pictures.read(path, own_pictures.REPORT_SIDE)),
                         self.file_opened)
        self.update_words()

    def take(self, mime):
        """What was dropped or pasted, when it holds a picture."""
        files = picture_files(mime)
        if files:
            self.add_files(files)
        elif mime.hasImage():
            self.add_shot(QImage(mime.imageData()))
        else:
            return False
        return True

    def file_opened(self, image, problem):
        self.opening -= 1
        if image is None:
            self.not_added(problem)
            return
        self.make_ready(self.place(image, None), image, problem)

    def not_added(self, problem):
        self.waiting = False     # Send was pressed: the player decides anew
        self.update_send()
        self.update_words()
        self.show_error(problem)

    def make_ready(self, thumb, image, problem):
        def ready(made, words):
            if thumb not in self.pictures:     # taken out meanwhile
                return
            if made is None:
                self.remove_picture(thumb)
                self.not_added(words or problem)
                return
            thumb.image, thumb.data = made     # the smaller one: the whole picture isn't kept
            self.collect()
        self.prepare(lambda: own_pictures.for_report(image, reports.MAX_IMAGE_BYTES), ready, first=True)

    def prepare(self, work, done, first=False):
        """``done(result, None)`` or ``done(None, words)`` after ``work``, off the UI thread, one at a time: two large
        photos at once would take the memory a game needs."""
        self.jobs.appendleft((work, done)) if first else self.jobs.append((work, done))
        self.next_job()

    def next_job(self):
        if self.job is not None or not self.jobs:
            return
        self.job = work, done = self.jobs.popleft()

        def finished(result, words=None):
            self.job = None
            done(result, words)
            self.next_job()
            if self.waiting and not self.busy():
                self.waiting = False
                self.send()

        def failed(error):
            finished(None, str(error) or NOT_ADDED)
        if self.later is not None:
            self.later(self, "report picture", lambda: own_pictures.asked(work), finished, failed)
            return
        try:
            result = own_pictures.asked(work)
        except ValueError as error:
            failed(error)
        else:
            finished(result)

    def busy(self):
        """Whether a picture isn't ready to go yet."""
        return bool(self.opening) or any(thumb.data is None for thumb in self.pictures)

    def place(self, image, data):
        thumb = Thumb(image, data, self.remove_picture, self.look)
        self.pictures.append(thumb)
        self.thumbs.insertWidget(self.thumbs.count() - 2, thumb)   # before "+ N more" and the stretch
        thumb.show()   # also when the form is already open
        self.update_pictures()
        return thumb

    def collect(self):
        self.draft.images = [thumb.data for thumb in self.pictures if thumb.data]

    def remove_picture(self, thumb):
        if self.sending or thumb not in self.pictures:
            return
        self.pictures.remove(thumb)
        self.error.hide()
        self.update_pictures()

        def gone():
            thumb.hide()
            self.thumbs.removeWidget(thumb)
            thumb.deleteLater()
        thumb.go(gone)

    def look(self, image):
        from .admin_reports import PictureView
        PictureView(self, image).exec()

    def big(self):
        parent = self.parentWidget()
        return BIG_LOW if parent is not None and parent.window().height() < 760 else BIG

    def update_pictures(self):
        self.collect()
        count = len(self.pictures)
        size = self.big() if count == 1 else (THUMB, THUMB)
        for thumb in self.pictures:
            thumb.fit(*size, alone=count == 1)
        self.zone.setVisible(count == 0)
        self.thumb_row.setVisible(count > 0)
        self.more.setVisible(0 < count < reports.MAX_IMAGES)
        self.update_words()
        if self.isVisible():
            self.adjustSize()

    def say_adding(self):
        self.adding = True
        self.update_words()

    def update_words(self):
        """The two places that add pictures: what they say, and whether they take one more."""
        if not self.opening:
            self.slow.stop()
            self.adding = False
        elif not self.adding and not self.slow.isActive():
            self.slow.start()
        self.zone.words.setText(ADDING if self.adding else ADD_WORDS)
        self.more.words.setText(ADDING if self.adding else f"+ {reports.MAX_IMAGES - len(self.pictures)} more")
        self.add_file.setEnabled(self.room_left() > 0 or self.opening > 0)
        self.add_window.setEnabled(self.room_left() > 0)

    def leave(self):
        """The form is closed: nothing more is opened, and a Send that still waited for a picture is off."""
        self.jobs.clear()
        self.waiting = False

    def choose_file(self):
        if self.has_room():
            self.add_files(QFileDialog.getOpenFileNames(self, "Add pictures", "", own_pictures.TYPES)[0])

    def grab_window(self):
        """A picture of Connect's own window: never the screen or another app."""
        window = self.window_ or self.parentWidget()
        if window is not None and self.has_room():
            self.add_shot(picture_of(window, dialogs=False))

    def paste_picture(self):
        mime = QGuiApplication.clipboard().mimeData()
        return mime is not None and self.take(mime)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Paste) and self.paste_picture():   # Ctrl+V with a picture
            return
        super().keyPressEvent(event)

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasImage() or picture_files(mime):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.take(event.mimeData())
        event.acceptProposedAction()

    # Diagnostics ---------------------------------------------------------------------------------
    def diagnostics(self):
        """Exactly what Attach diagnostics sends: redacted."""
        return reports.redact(self.diagnostics_text() or "")[:reports.MAX_DIAGNOSTICS]

    def toggle_preview(self):
        if self.preview.isVisible():
            self.preview.hide()
            self.preview_button.setText(PREVIEW)
        else:
            self.preview.setPlainText(self.diagnostics() or "Nothing to attach.")
            self.preview.show()
            self.preview_button.setText("Hide")
        self.adjustSize()

    # Send ------------------------------------------------------------------------------------------
    def update_send(self):
        self.draft.text = self.what.toPlainText()
        going = self.sending or self.waiting
        self.confirm_button.setText("Sending…" if going else "Send")
        self.confirm_button.setEnabled(bool(self.draft.text.strip()) and not going)

    def show_error(self, words):
        self.error.setText(words)
        self.error.show()

    def send(self):
        if self.sending or self.waiting:
            return
        self.draft.text = self.what.toPlainText()
        self.draft.expected = ""   # 21 Dec: one field; "what happened" says it
        self.draft.diagnostics = self.diagnostics_text() if self.attach.isChecked() else None
        problem = self.draft.problem()
        if problem:
            self.show_error(problem)
            return
        if self.busy():
            self.waiting = True      # goes by itself once the last picture is ready (next_job)
            self.update_send()
            return
        self.collect()
        draft = dataclasses.replace(self.draft)
        if self.run is None:
            self.sent(*self.model.send(draft))
            return
        self.sending = True
        self.update_send()
        if not self.run(lambda: self.model.send(draft), self.sent_off_thread):
            self.sending = False     # sharever.app can't be reached now
            self.update_send()
            self.sent(None, reports.NOT_NOW)

    def sent_off_thread(self, result, _error):
        import shiboken6
        if not shiboken6.isValid(self):
            return
        self.sending = False
        self.update_send()
        entry, error = result if isinstance(result, tuple) else (None, reports.NOT_NOW)
        self.sent(entry, error)

    def sent(self, entry, error):
        if entry is None:
            self.show_error(error)
            return
        self.result = (entry, error)
        self.accept()


class ReportsList(QWidget):
    """My reports, and Reports from everyone for an admin."""

    def __init__(self, model, now=time.time, mine_title=True, run=None):
        """``run(work, done)``: read the server's lists off the UI thread; the ones on this PC show at once."""
        super().__init__()
        self.model = model
        self.run = run
        self.mine_title = mine_title   # off inside the My reports dialog, whose own title says it
        self.now = now
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(10)
        self.everyone_box = None
        self.refresh()

    def section(self, title, entries, replies=False):
        box = QVBoxLayout()
        box.setSpacing(6)
        if title:
            box.addWidget(label(title, "card-title"))
        if not entries:
            box.addWidget(label(NONE_YET, "muted"))
        seen = self.model.store.seen_replies() if replies else {}
        self.unread = getattr(self, "unread", {})
        for entry in entries:
            row = QHBoxLayout()
            row.setSpacing(10)
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(label(entry.title, "row-title", wrap=True))
            bits = [time.strftime("%d %b %Y, %H:%M", time.localtime(entry.created))]
            if entry.pictures:
                bits.append(f"{entry.pictures} picture{'s' if entry.pictures != 1 else ''}")
            if entry.diagnostics:
                bits.append("diagnostics")
            words.addWidget(label(" · ".join(bits), "small"))
            row.addLayout(words, 1)
            row.addWidget(Pill(entry.status_text, "success" if entry.status in ("sent", "seen", "fixed")
                               else "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
            box.addLayout(row)
            if replies and entry.replies:
                # the owner's answers under the report; the ones not seen before wear a small dot.
                fresh = len(entry.replies) - seen.get(entry.report_id, 0)
                for index, (at, words) in enumerate(entry.replies):
                    line = QHBoxLayout()
                    line.setContentsMargins(14, 0, 0, 0)
                    line.setSpacing(8)
                    if index >= len(entry.replies) - fresh:
                        from ..components import Dot
                        dot = Dot("accent", 7)
                        dot.setToolTip("New reply")
                        line.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
                    answer = label(f"András: {words}", "small", wrap=True)
                    answer.setToolTip(time.strftime("%d %b %Y, %H:%M", time.localtime(at)) if at else "")
                    line.addWidget(answer, 1)
                    box.addLayout(line)
                self.unread[entry.report_id] = len(entry.replies)
        return box

    def refresh(self):
        while self.column.count():
            item = self.column.takeAt(0)
            self._drop(item)
        if self.run is not None and self.model.client is not None:
            # This PC's list now; the server's word (and, for an admin, everyone's) when it comes.
            self.show_lists(self.model.store.load(), False, [])

            def read():
                admin = self.model.is_admin()
                return self.model.mine(), admin, (self.model.everyone() if admin else [])

            if self.run(read, lambda result, _error: self.read_back(result)):
                return
        admin = self.model.is_admin()
        self.show_lists(self.model.mine(), admin, self.model.everyone() if admin else [])

    def read_back(self, result):
        import shiboken6
        if not shiboken6.isValid(self) or not isinstance(result, tuple):
            return
        while self.column.count():
            self._drop(self.column.takeAt(0))
        self.show_lists(*result)

    def show_lists(self, mine, admin, everyone):
        self.mine, self.admin, self.everyone = sorted(mine, key=lambda e: e.created, reverse=True), admin, everyone
        self.column.addLayout(self.section(MY_REPORTS if self.mine_title or admin else "", self.mine, replies=True))
        if self.unread:   # on screen now: next time they're not new
            try:
                self.model.store.mark_replies_seen(self.unread)
            except OSError:
                pass
        if admin:   # only for the admin role: every player's reports open in their own window
            row = QHBoxLayout()
            row.addWidget(label(EVERYONE, "card-title"), 1)
            self.open_admin = button("Open reports", self.show_admin, "primary", "bug")
            row.addWidget(self.open_admin)
            self.column.addLayout(row)

    def show_admin(self):
        from .admin_reports import AdminReports
        AdminReports(self.window(), self.model.client, self.run).exec()

    def _drop(self, item):
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout() is not None:
            layout = item.layout()
            while layout.count():
                self._drop(layout.takeAt(0))
            layout.deleteLater()


class ReportsDialog(Dialog):
    """My reports (and, for an admin, everyone's) after Send, or from ☰ → My reports."""
    WIDTH = MEDIUM

    def __init__(self, parent, model, saved_only=False, run=None):
        super().__init__(parent, MY_REPORTS, SAVED_LINE if saved_only else "", confirm="Done", cancel=None)
        self.list = ReportsList(model, mine_title=False, run=run)
        self.body.addWidget(self.list)
