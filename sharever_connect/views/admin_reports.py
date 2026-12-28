"""Reports, for the admin (21 Dec, the owner: "where do I see the reports?"). Four tabs (New, Seen, Fixed, Closed)
over every player's reports; a report opens in place: what happened, what was expected, the pictures (a click
shows one big), the diagnostics folded away, who sent it (a display name only), the app version and Windows,
its status to change, and a reply to the player. Opening a New report marks it Seen.

Every call goes through ``run(work, done)``, off the UI thread (window.report_run). Nothing here logs what a
report says."""

import math
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..components import LARGE, COLORS, Dialog, IconTile, OneLine, Pill, Reveal, button, divider, label
from ..plain_buttons import QPushButton
from ..report_client import REPLY_MAX, SERVER_STATUSES
from ..theme import TabStrip

TITLE = "Reports"
WORDS = {"new": "New", "seen": "Seen", "fixed": "Fixed", "closed": "Closed"}
TONES = {"new": "warning", "seen": "neutral", "fixed": "success", "closed": "neutral"}
NONE_HERE = "Nothing here."
LOADING = "Loading…"
FAILED = "Couldn't reach Sharever. Try again in a moment."
REPLY_HINT = "Reply to the player…"
REPLIED = "Reply sent ✓"
TOO_MANY = "This report has the most replies it can take."
PICTURE = 64


def when(stamp):
    return time.strftime("%d %b %Y, %H:%M", time.localtime(stamp)) if stamp else ""


class ReportRow(QFrame):
    """One report in a list: title, who and when, its pictures and replies, its status. A frame, not a button:
    the app's button styles cap a button's height, which squeezed the row to 18 px (build18: an empty box)."""

    clicked = Signal()

    def __init__(self, report, opened):
        super().__init__()
        self.report = report
        self.setObjectName("reportRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{report['title']}, {WORDS[report['state']]}")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        row.addWidget(IconTile("bug", 32), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = OneLine(report["title"], "row-title")
        words.addWidget(self.title)
        bits = [report["reporter"], when(report["created"])]
        if report["pictures"]:
            bits.append(f"{report['pictures']} picture{'s' if report['pictures'] != 1 else ''}")
        if report["replies"]:
            bits.append(f"{len(report['replies'])} repl{'ies' if len(report['replies']) != 1 else 'y'}")
        self.line = OneLine(" · ".join(b for b in bits if b), "small")
        words.addWidget(self.line)
        row.addLayout(words, 1)
        self.pill = Pill(WORDS[report["state"]], TONES[report["state"]])
        row.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setMinimumHeight(56)
        self.setStyleSheet(f"QFrame#reportRow {{ border-radius: 10px; background: transparent; }}"
                           f"QFrame#reportRow:hover {{ background: {COLORS['hover']}; }}")
        self.clicked.connect(lambda: opened(report))

    def click(self):
        self.clicked.emit()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            return
        super().mouseReleaseEvent(event)


class PictureView(Dialog):
    """One picture, big and whole: the dialog is as wide as the picture (0.5.8 kept it at 760 and cut both sides off)."""
    WIDTH = 560
    MAX_WIDTH = 1100
    AROUND = 170   # what the dialog itself takes above and below the picture

    def __init__(self, parent, picture):
        """``picture``: a QImage, or a file's bytes."""
        super().__init__(parent, "Picture", confirm="Close", cancel=None, header_icon="image")
        image = picture if isinstance(picture, QImage) else QImage.fromData(picture)
        ratio = self.devicePixelRatioF()
        screen = self.screen().availableGeometry()
        margins = self.layout().contentsMargins()
        beside = margins.left() + margins.right()
        wide = min(self.MAX_WIDTH, int(screen.width() * 0.9)) - beside
        tall = max(200, min(700, self.room(screen) - self.AROUND))
        pixmap = QPixmap.fromImage(image.scaled(round(wide * ratio), round(tall * ratio), Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation))
        pixmap.setDevicePixelRatio(ratio)
        shown = QLabel()
        shown.setAlignment(Qt.AlignmentFlag.AlignCenter)
        shown.setPixmap(pixmap)
        self.body.addWidget(shown)
        self.setMinimumWidth(max(self.WIDTH, math.ceil(pixmap.width() / ratio) + beside))


class ReportDetail(QWidget):
    """One report, whole, with its status buttons and a reply."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.report = None
        self.pictures = []
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        top = QHBoxLayout()
        self.back = button("Back", owner.show_list, "ghost", "Back")
        top.addWidget(self.back)
        top.addStretch(1)
        self.pill = Pill("", "neutral")
        top.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        column.addLayout(top)
        self.title = label("", "card-title", wrap=True)
        column.addWidget(self.title)
        self.meta = label("", "small", wrap=True)
        column.addWidget(self.meta)
        self.states = QHBoxLayout()
        self.states.setSpacing(6)
        self.state_buttons = {}
        for state in SERVER_STATUSES:
            choice = button(WORDS[state], lambda checked=False, s=state: owner.set_state(s), "secondary")
            choice.setCheckable(True)
            choice.setProperty("vote", True)   # the round pill; the chosen one filled
            self.state_buttons[state] = choice
            self.states.addWidget(choice)
        self.states.addStretch(1)
        column.addLayout(self.states)
        column.addWidget(divider())
        self.text = label("", "body", wrap=True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.text)
        self.expected = label("", "muted", wrap=True)
        self.expected.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.expected)
        self.picture_row = QHBoxLayout()
        self.picture_row.setSpacing(8)
        self.picture_row.addStretch(1)
        column.addLayout(self.picture_row)
        self.diagnostics_button = button("Diagnostics", self.toggle_diagnostics, "link")
        column.addWidget(self.diagnostics_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setReadOnly(True)
        self.diagnostics.setFixedHeight(180)
        self.diagnostics.setAccessibleName("Diagnostics")
        self.diagnostics.hide()
        column.addWidget(self.diagnostics)
        column.addWidget(divider())
        self.replies = QVBoxLayout()
        self.replies.setSpacing(6)
        column.addLayout(self.replies)
        self.reply = QPlainTextEdit()
        self.reply.setPlaceholderText(REPLY_HINT)
        self.reply.setFixedHeight(72)
        self.reply.setAccessibleName("Reply to the player")
        self.reply.textChanged.connect(self.update_send)
        column.addWidget(self.reply)
        send_row = QHBoxLayout()
        self.note = label("", "small")
        send_row.addWidget(self.note, 1)
        self.send = button("Send reply", owner.send_reply, "primary", "send")
        send_row.addWidget(self.send)
        column.addLayout(send_row)
        self.update_send()

    def update_send(self):
        words = self.reply.toPlainText().strip()
        self.send.setEnabled(bool(words) and len(words) <= REPLY_MAX and self.report is not None)

    def toggle_diagnostics(self):
        motion = Reveal.of(self.diagnostics)   # the shared fold: the replies below glide, both ways
        motion.set_open(self.diagnostics.isHidden() or not motion.target)

    def show_report(self, report):
        self.report = report
        self.title.setText(report["title"])
        bits = [report["reporter"], when(report["created"])]
        if report.get("app_version"):
            bits.append(f"Connect {report['app_version']}")
        if report.get("os"):
            bits.append(report["os"])
        self.meta.setText(" · ".join(b for b in bits if b))
        self.show_state(report["state"])
        self.text.setText(report.get("text") or "")
        self.expected.setText(f"Expected: {report['expected']}" if report.get("expected") else "")
        self.expected.setVisible(bool(report.get("expected")))
        diagnostics = report.get("diagnostics") if isinstance(report.get("diagnostics"), str) else None
        self.diagnostics.setPlainText(diagnostics or "")
        self.diagnostics.hide()
        self.diagnostics_button.setVisible(bool(diagnostics))
        while self.picture_row.count() > 1:
            item = self.picture_row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.pictures = []
        self.show_replies(report.get("replies") or ())
        self.note.setText("")
        self.update_send()

    def add_picture(self, data):
        image = QImage.fromData(data)
        if image.isNull():
            return
        thumb = QPushButton()
        thumb.setProperty("soft", True)
        thumb.setCursor(Qt.CursorShape.PointingHandCursor)
        thumb.setToolTip("Show it big")
        thumb.setAccessibleName("Picture")
        thumb.setIcon(QPixmap.fromImage(image.scaled(PICTURE, PICTURE, Qt.AspectRatioMode.KeepAspectRatio,
                                                     Qt.TransformationMode.SmoothTransformation)))
        thumb.setIconSize(thumb.icon().availableSizes()[0] if thumb.icon().availableSizes() else image.size())
        thumb.setFixedSize(PICTURE + 4, PICTURE + 4)
        thumb.clicked.connect(lambda: PictureView(self.window(), data).exec())
        self.pictures.append(thumb)
        self.picture_row.insertWidget(self.picture_row.count() - 1, thumb)
        thumb.show()

    def show_state(self, state):
        self.pill.set(WORDS[state], TONES[state])
        for name, choice in self.state_buttons.items():
            choice.setChecked(name == state)
            if choice.property("voted") != (name == state):
                choice.setProperty("voted", name == state)
                choice.style().unpolish(choice)
                choice.style().polish(choice)

    def show_replies(self, replies):
        while self.replies.count():
            item = self.replies.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for at, words in replies:
            line = label(f"{words}", "body", wrap=True)
            line.setToolTip(when(at))
            line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.replies.addWidget(line)


class AdminReports(Dialog):
    WIDTH = LARGE

    def __init__(self, parent, client, run):
        super().__init__(parent, TITLE, confirm="Done", cancel=None, header_icon="bug")
        self.client = client
        self.run = run
        self.state = "new"
        self.reports = []
        self.tabs = TabStrip()
        for state in SERVER_STATUSES:
            self.tabs.add(state, WORDS[state], lambda s=state: self.show_state(s))
        self.pages = QStackedWidget()
        self.list_page = QWidget()
        list_column = QVBoxLayout(self.list_page)
        list_column.setContentsMargins(0, 0, 0, 0)
        list_column.setSpacing(8)
        list_column.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)
        self.rows_box = QWidget()
        self.rows = QVBoxLayout(self.rows_box)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(2)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(self.rows_box)
        scroll.setMinimumHeight(360)
        list_column.addWidget(scroll, 1)
        self.status = label("", "muted")
        list_column.addWidget(self.status)
        self.more = button("Show more", self.load_more, "link")
        self.more.hide()
        list_column.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)
        self.detail = ReportDetail(self)
        detail_scroll = QScrollArea()
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        detail_scroll.setWidget(self.detail)
        detail_scroll.setMinimumHeight(420)
        self.pages.addWidget(self.list_page)
        self.pages.addWidget(detail_scroll)
        self.body.addWidget(self.pages)
        self.next = None
        self.show_state("new", animate=False)

    # Calls --------------------------------------------------------------------------------------
    def call(self, work, done):
        def back(result, error):
            import shiboken6
            if shiboken6.isValid(self):
                done(result, error)
        if self.run is None or not self.run(work, back):
            try:
                result, error = work(), None
            except Exception as problem:   # noqa: BLE001 - the words only, never the report
                result, error = None, problem
            back(result, error)

    # The list -----------------------------------------------------------------------------------
    def show_state(self, state, animate=True):
        self.state = state
        self.tabs.select(state, animate)
        self.pages.setCurrentIndex(0)
        self.reports, self.next = [], None
        self.fill([])
        self.status.setText(LOADING)
        self.call(lambda: self.client.admin_list(state), lambda result, error: self.listed(state, result, error))

    def load_more(self):
        state, cursor = self.state, self.next
        if cursor:
            self.call(lambda: self.client.admin_list(state, cursor),
                      lambda result, error: self.listed(state, result, error, more=True))

    def listed(self, state, result, error, more=False):
        if state != self.state:
            return
        if error is not None or not isinstance(result, tuple):
            self.status.setText(FAILED)
            return
        items, self.next = result
        self.reports = (self.reports if more else []) + list(items)
        self.fill(self.reports)
        self.status.setText("" if self.reports else NONE_HERE)
        self.status.setVisible(not self.reports)
        self.more.setVisible(bool(self.next))

    def fill(self, reports):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for report in reports:
            self.rows.addWidget(ReportRow(report, self.open_report))
        self.rows.addStretch(1)

    def show_list(self):
        self.pages.setCurrentIndex(0)
        self.show_state(self.state, animate=False)

    # One report ---------------------------------------------------------------------------------
    def open_report(self, report):
        self.detail.show_report(report)
        self.pages.setCurrentIndex(1)
        report_id = report["report_id"]
        self.call(lambda: self.client.admin_get(report_id), lambda result, error: self.got(report_id, result, error))

    def got(self, report_id, found, error):
        if self.detail.report is None or self.detail.report["report_id"] != report_id:
            return
        if error is not None or not isinstance(found, dict):
            self.detail.note.setText(FAILED)
            return
        self.detail.show_report(found)
        if found["state"] == "new":   # opened: it's been seen
            self.set_state("seen")
        for url in found.get("picture_urls") or ():
            self.call(lambda u=url: self.client.fetch_picture(u),
                      lambda data, problem, rid=report_id: self.picture(rid, data, problem))

    def picture(self, report_id, data, error):
        if error is None and data and self.detail.report is not None and \
                self.detail.report["report_id"] == report_id:
            self.detail.add_picture(data)

    def set_state(self, state):
        report = self.detail.report
        if report is None or state not in SERVER_STATUSES:
            return
        before = report["state"]
        report["state"] = state
        self.detail.show_state(state)
        report_id = report["report_id"]

        def done(_result, error):
            if error is not None and self.detail.report is report:
                report["state"] = before
                self.detail.show_state(before)
                self.detail.note.setText(FAILED)
        self.call(lambda: self.client.admin_status(report_id, state), done)

    def send_reply(self):
        report = self.detail.report
        words = self.detail.reply.toPlainText().strip()
        if report is None or not words:
            return
        self.detail.send.setEnabled(False)
        report_id = report["report_id"]

        def done(_result, error):
            if self.detail.report is not report:
                return
            if error is not None:
                self.detail.note.setText(TOO_MANY if "conflict" in str(error) else FAILED)
                self.detail.update_send()
                return
            report["replies"] = tuple(report.get("replies") or ()) + ((time.time(), words),)
            self.detail.show_replies(report["replies"])
            self.detail.reply.clear()
            self.detail.note.setText(REPLIED)
        self.call(lambda: self.client.admin_reply(report_id, words), done)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.pages.currentIndex() == 1:
            self.show_list()
            return
        super().keyPressEvent(event)

    def back_one(self):
        if self.pages.currentIndex() == 1:
            self.show_list()
            return True
        return False
