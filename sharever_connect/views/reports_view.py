"""Report a problem, in Connect (build13 plan, step 6; hidden behind SHAREVER_REPORTS=1).

ReportComposer: what happened, up to five pictures (drop, paste, a file, or a picture of Connect's own window; F8
brings one along, quick_report) and technical details, on by default, with a look at exactly what goes. A picture
alone shows big, so it can be read before it is sent; a click shows any of them larger.
ReportsList: My reports, and for an admin every player's reports. Esc or Close leaves at any step, and nothing
is sent until Send is pressed."""

import time

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
from PySide6.QtGui import QBrush, QGuiApplication, QImage, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QVBoxLayout, QWidget)

from .. import reports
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


def _bytes(image, kind, quality=-1):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, kind, quality)
    buffer.close()
    return bytes(data)


def png_bytes(image):
    """A QImage or QPixmap as bytes a report takes (empty when it can't be): PNG, or for one that is too big for a
    report (a 4K window, a game's screenshot) JPEG, made smaller only when that isn't enough either."""
    if isinstance(image, QPixmap):
        image = image.toImage()
    if not isinstance(image, QImage) or image.isNull():
        return b""
    data = _bytes(image, "PNG")
    while len(data) > reports.MAX_IMAGE_BYTES:
        data = _bytes(image, "JPEG", 90)
        image = image.scaled(image.size() * 0.75, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    return data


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

    def __init__(self, data, remove, look=None):
        super().__init__()
        self.data = data
        self.look = look
        self.going = False
        self.image = QImage.fromData(data)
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
        shown = QPixmap.fromImage(self.image.scaled(round(width * ratio), round(height * ratio),
                                                    Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))
        self.picture.setPixmap(rounded(shown, 8 * ratio, ratio))
        self.picture.setGeometry(0, 0, width, height)
        self.setFixedSize(width, height)
        self.remove.move(width - REMOVE_SIZE - 4, 4)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.look is not None and not self.going \
                and self.rect().contains(event.position().toPoint()):
            self.look(self.data)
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
        self.words = label(f"<b>{ADD_PICTURES}</b> · {UP_TO}", "small")
        self.words.setTextFormat(Qt.TextFormat.RichText)
        self.words.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.words)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.choose()
            return
        super().mouseReleaseEvent(event)


class ReportComposer(Dialog):
    WIDTH = MEDIUM

    def __init__(self, parent, model, diagnostics_text=None, window=None, run=None, picture=None):
        """``run(work, done)``: how Send reaches sharever.app off the UI thread (None: here, for tests and
        for a report kept on this PC). ``picture``: one to start with (F8's when it opened the report)."""
        super().__init__(parent, TITLE, "", confirm="Send", cancel="Cancel", header_icon="bug")
        self.model = model
        self.run = run
        self.sending = False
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
        self.what = QPlainTextEdit()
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
            self.add_picture(png_bytes(picture))

    # Pictures ------------------------------------------------------------------------------------
    def add_picture(self, data):
        if not self.draft.add_image(data):
            self.show_error("Up to 5 pictures, PNG or JPEG, each under 4 MB." if data else
                            "That picture couldn't be read.")
            return False
        thumb = Thumb(self.draft.images[-1], self.remove_picture, self.look)
        self.thumbs.insertWidget(self.thumbs.count() - 2, thumb)   # before "+ N more" and the stretch
        thumb.show()   # also when the form is already open
        self.update_pictures()
        return True

    def remove_picture(self, thumb):
        for index, data in enumerate(self.draft.images):
            if data is thumb.data:
                del self.draft.images[index]
                break
        self.update_pictures()

        def gone():
            thumb.hide()
            self.thumbs.removeWidget(thumb)
            thumb.deleteLater()
        thumb.go(gone)

    def look(self, data):
        from .admin_reports import PictureView
        PictureView(self, data).exec()

    def big(self):
        parent = self.parentWidget()
        return BIG_LOW if parent is not None and parent.window().height() < 760 else BIG

    def update_pictures(self):
        count = len(self.draft.images)
        size = self.big() if count == 1 else (THUMB, THUMB)
        for thumb in self.thumb_row.findChildren(Thumb, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if not thumb.going and any(data is thumb.data for data in self.draft.images):
                thumb.fit(*size, alone=count == 1)
        full = count >= reports.MAX_IMAGES
        self.add_file.setEnabled(not full)
        self.add_window.setEnabled(not full)
        self.zone.setVisible(count == 0)
        self.thumb_row.setVisible(count > 0)
        self.more.words.setText(f"+ {reports.MAX_IMAGES - count} more")
        self.more.setVisible(0 < count < reports.MAX_IMAGES)
        self.error.hide()
        if self.isVisible():
            self.adjustSize()

    def choose_file(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add pictures", "", "Pictures (*.png *.jpg *.jpeg)")
        for path in paths[:reports.MAX_IMAGES - len(self.draft.images)]:
            self.add_picture(png_bytes(QImage(path)))

    def grab_window(self):
        """A picture of Connect's own window: never the screen or another app."""
        window = self.window_ or self.parentWidget()
        if window is not None:
            self.add_picture(png_bytes(picture_of(window, dialogs=False)))

    def paste_picture(self):
        image = QGuiApplication.clipboard().image()
        if not image.isNull():
            return self.add_picture(png_bytes(image))
        return False

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Paste) and self.paste_picture():   # Ctrl+V with a picture
            return
        super().keyPressEvent(event)

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasImage() or any(u.toLocalFile().lower().endswith((".png", ".jpg", ".jpeg")) for u in mime.urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        mime = event.mimeData()
        if mime.hasImage():
            self.add_picture(png_bytes(QImage(mime.imageData())))
        for url in mime.urls():
            path = url.toLocalFile()
            if path.lower().endswith((".png", ".jpg", ".jpeg")):
                self.add_picture(png_bytes(QImage(path)))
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
        self.confirm_button.setEnabled(bool(self.draft.text.strip()))

    def show_error(self, words):
        self.error.setText(words)
        self.error.show()

    def send(self):
        if self.sending:
            return
        self.draft.text = self.what.toPlainText()
        self.draft.expected = ""   # 21 Dec: one field; "what happened" says it
        self.draft.diagnostics = self.diagnostics_text() if self.attach.isChecked() else None
        if self.run is None:
            self.sent(*self.model.send(self.draft))
            return
        problem = self.draft.problem()
        if problem:
            self.show_error(problem)
            return
        self.sending = True
        self.confirm_button.setEnabled(False)
        self.confirm_button.setText("Sending…")
        draft = self.draft
        if not self.run(lambda: self.model.send(draft), self.sent_off_thread):
            self.sending = False
            self.sent(*self.model.send(draft))   # sharever.app can't be reached: kept on this PC

    def sent_off_thread(self, result, _error):
        import shiboken6
        if not shiboken6.isValid(self):
            return
        self.sending = False
        self.confirm_button.setText("Send")
        self.confirm_button.setEnabled(True)
        entry, error = result if isinstance(result, tuple) else (None, "Couldn’t send it. Try again.")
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
