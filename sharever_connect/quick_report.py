"""F8: Report a problem from wherever the player is, with a picture of Connect as it was when they pressed it.

The picture is Connect's own window with the dialogs open on it, never the screen or another app. What a report never
carries in words is covered in the picture too: passwords, and every text a report would clean (e-mail and IP
addresses, keys, folders with a name in them). The report shows the picture before anything is sent."""

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QPlainTextEdit, QTextEdit

from . import reports
from .components import ends_painters

KEY = "F8"
SECRET_NAMES = ("password", "code", "e-mail", "email")
COVER = QColor("#2B2527")


def open_dialogs(window):
    """The dialogs that lie over ``window``, the lowest first."""
    found = []
    dialog = QApplication.activeModalWidget()
    while isinstance(dialog, QDialog) and dialog is not window:
        found.insert(0, dialog)
        parent = dialog.parentWidget()
        dialog = parent.window() if parent is not None else None
    return [dialog for dialog in found if dialog.isVisible()]


def _secret(widget):
    """Whether ``widget`` shows something a report must not carry."""
    if isinstance(widget, QLineEdit):
        text = widget.text()
        if not text:
            return False
        names = f"{widget.accessibleName()} {widget.placeholderText()}".lower()
        if widget.echoMode() != QLineEdit.EchoMode.Normal or any(name in names for name in SECRET_NAMES):
            return True
    elif isinstance(widget, QLabel):
        text = widget.text()
    else:
        text = widget.toPlainText()
    return bool(text) and reports.redact(text) != text


def secret_places(top):
    """What to cover on ``top``, in its own coordinates."""
    places = []
    for kind in (QLineEdit, QLabel, QPlainTextEdit, QTextEdit):
        for widget in top.findChildren(kind):
            if widget.window() is top and widget.isVisible() and _secret(widget):
                seen = widget.visibleRegion().boundingRect()
                if not seen.isEmpty():
                    places.append(QRect(widget.mapTo(top, seen.topLeft()), seen.size()))
    return places


@ends_painters
def picture_of(window, dialogs=True):
    """Connect as the player sees it (a QPixmap): the window, the dialogs on it (unless ``dialogs`` is off), and every
    secret covered."""
    layers = [(window, QPoint(0, 0))]
    origin = window.mapToGlobal(QPoint(0, 0))
    layers += [(dialog, dialog.mapToGlobal(QPoint(0, 0)) - origin) for dialog in (open_dialogs(window) if dialogs else ())]
    picture = window.grab()
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    for top, at in layers:
        if top is not window:
            painter.drawPixmap(at, top.grab())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(COVER)
        for place in secret_places(top):
            painter.drawRoundedRect(place.translated(at), 4, 4)
    painter.end()
    return picture


class QuickReport:
    """The key. Qt keeps a window's shortcuts from working while a dialog is open on it, so each dialog gets the same
    key when it comes to the front."""

    def __init__(self, window):
        self.window = window
        self.picture = None   # for the report that opens now (views/reports_view.ReportComposer)
        self.open = False
        self.give_key(window)
        QApplication.instance().focusWindowChanged.connect(self.front_changed)

    def give_key(self, widget):
        shortcut = QShortcut(QKeySequence(KEY), widget)
        shortcut.setAutoRepeat(False)
        shortcut.activated.connect(self.run)
        widget.setProperty("quickReport", True)
        return shortcut

    def front_changed(self, *_):
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QDialog) and not dialog.property("quickReport") and self.over_window(dialog):
            self.give_key(dialog)

    def over_window(self, widget):
        while widget is not None and widget is not self.window:
            widget = widget.parentWidget()
        return widget is not None

    def run(self):
        """Take the picture, then open the report. Nothing while a report is already open."""
        if self.open:
            return
        self.open = True
        try:
            self.picture = picture_of(self.window)
            self.window.report_problem()
        finally:
            self.open, self.picture = False, None
