"""The sign-in screens: pick a name and play; or, with an account already, another PC, the backup e-mail or Google.
Drawn from SignInFlow.

The window keeps its top bar; the sidebar and search are away while these show. One card in the middle of a plain
near-black page, with "Early test · version · Need help?" at its foot. A step change fades the form only (70 ms out,
150 ms in, nothing slides). A refused field shakes (260 ms, 6/4/2 px), then its line opens (200 ms). While this PC is
set up one mark turns, then ticks."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QIcon, QKeySequence, QPainter,
                           QPainterPath, QPen, QPixmap, QShortcut)
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy,
                               QStackedWidget, QVBoxLayout, QWidget)

from ..components import (ASSETS, COLORS, FadeCover, Spinner, _render_svg, backdrop_of, icon_pixmap,
                          reduces_motion, update_busy)
from ..plain_buttons import QPushButton
from ..signin_flow import (BROWSER, CODE, CODE_DIGITS, EMAIL, EXISTING, NAME_MAX, OTHER_PC, SETTING_UP, STOPPED, TEN_PCS,
                           USERNAME, WELCOME, tidy_name)
from .. import error_registry
from ..signin_errors import NBH
from ..theme import SmoothScroll, Tween, soft_ease
from ..painting import ends_painters
from ..layouts import widget_at

FORM_WIDTH = 384
WELCOME_TITLE = "Share your worlds!"                       # 21 Dec (the owner)
WELCOME_TEXT = "Pick a name. Friends find you by it."
NEITHER = "Neither of these? Then the account can’t be opened again. Go back and pick a new name."
# while this PC's key is there and only doesn't open (a virus scanner has it, or Windows isn't ready)
NEITHER_YET = "Neither of these? Restart this PC first. Only if that doesn’t help, go back and pick a new name."
PAGE_COLOUR = "#0A0909"   # plain near-black under the column (build13)
FRAME_COLOUR = "#0F0D0E"  # the card the forms sit on (21 Dec): a step lighter than the page, flat so a fade matches
FRAME_PAD = 32
GLOW = 3   # room at a form's sides for a focused field's soft ring (FocusRing): the stack cut it off there
GLOW_RADIUS = 300         # the cursor's soft red light (21 Dec), in logical pixels
GLOW_PEAK = 0.10          # its strength in the middle: faint
GLOW_FOLLOW_MS = 260      # it trails the cursor a little
GLOW_FADE_MS = 300        # and fades in and out
STAGGER_MS = 300          # the first form's rows come up one after another over this long
STAGGER_ROW_MS = 150
OUT_MS, IN_MS = 70, 150          # the form's fade-through
SHAKE_MS = 260
ERROR_OPEN_MS = 200
TICK_MS = 160
HOME_OUT_MS, HOME_IN_MS = 120, 180
DIGIT_POP_MS = 120       # a code box's digit grows a little and settles
PASTE_STEP_MS = 30       # a pasted code fills the boxes left to right, one every 30 ms

WARNING_TRIANGLE = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#F87171" '
                    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
                    '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>'
                    '<path d="M12 9v4"/><path d="M12 17h.01"/></svg>')
CHEVRON_LEFT = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#A39C9D" '
                'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 18-6-6 6-6"/></svg>')
HOURGLASS = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{c}"><path d="M6 2h12v2h-1v3.2a5 5 '
             '0 0 1-2.2 4.1L13.3 12l1.5.7A5 5 0 0 1 17 16.8V20h1v2H6v-2h1v-3.2a5 5 0 0 1 2.2-4.1l1.5-.7-1.5-.7A5 5 0 '
             '0 1 7 7.2V4H6z"/></svg>')
CROSS = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="{c}"/>'
         '<path d="M8.5 8.5l7 7M15.5 8.5l-7 7" stroke="#2A0F12" stroke-width="2.2" stroke-linecap="round"/></svg>')
MAIL = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{c}"><path d="M3.5 5h17A1.5 1.5 0 0 '
        '1 22 6.5v11a1.5 1.5 0 0 1-1.5 1.5h-17A1.5 1.5 0 0 1 2 17.5v-11A1.5 1.5 0 0 1 3.5 5zm.9 2.2v.3l7.6 5.2 7.6-5.2'
        'v-.3z"/></svg>')
PCS = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{c}"><path d="M2 5.5A1.5 1.5 0 0 1 3.5 4h13'
       'A1.5 1.5 0 0 1 18 5.5V8h-4.5A2.5 2.5 0 0 0 11 10.5V16H3.5A1.5 1.5 0 0 1 2 14.5zM6 18h5v2H6z"/>'
       '<path d="M13.5 9.5h7A1.5 1.5 0 0 1 22 11v8a1.5 1.5 0 0 1-1.5 1.5h-7A1.5 1.5 0 0 1 12 19v-8a1.5 1.5 0 0 1 '
       '1.5-1.5zm2 9h3"/></svg>')

STYLE = f"""
QWidget#signin QLabel[role="signin-title"] {{ font-size: 30px; font-weight: 700; letter-spacing: -0.4px; }}
QWidget#signin QLabel[role="signin-sub"] {{ color: {COLORS['secondary']}; font-size: 16px; }}
QWidget#signin QLabel[role="signin-label"] {{ font-size: 14px; font-weight: 600; }}
QWidget#signin QLabel[role="signin-small"] {{ color: {COLORS['secondary']}; font-size: 13px; }}
QWidget#signin QLabel[role="signin-error"] {{ color: #F87171; font-size: 13px; }}
QWidget#signin QLabel[role="signin-row"] {{ font-size: 15px; }}
QWidget#signin QLabel[role="signin-row"][pending="true"] {{ color: {COLORS['secondary']}; }}
QWidget#signin QLabel[role="signin-code"] {{ font-size: 30px; font-weight: 700; letter-spacing: 5px; }}
QWidget#signin QLabel[role="signin-card-title"] {{ font-size: 16px; font-weight: 600; }}
QWidget#signin QLabel#signinTile {{ background: rgba(229, 32, 46, 0.16); border-radius: 12px; }}
QWidget#signin QLabel#signinStep {{ background: {COLORS['accentAction']}; color: #FFFFFF; border-radius: 13px;
  font-size: 13px; font-weight: 700; }}
QWidget#signin QFrame#signinFrame {{ background: {FRAME_COLOUR}; border: 1px solid rgba(255, 255, 255, 0.07);
  border-top-color: rgba(255, 255, 255, 0.11); border-radius: 22px; }}
QWidget#signin QFrame#signinCard {{ background: #141112; border: 1px solid rgba(255, 255, 255, 0.10);
  border-radius: 12px; }}
QWidget#signin QFrame#signinError {{ background: rgba(229, 32, 46, 0.07); border: 1px solid rgba(229, 32, 46, 0.45);
  border-radius: 12px; }}
QWidget#signin QFrame#signinRule {{ background: rgba(255, 255, 255, 0.10); border: 0; }}
QWidget#signin QPushButton[scale="signin"] {{ min-height: 46px; max-height: 46px; border-radius: 10px;
  font-size: 15px; font-weight: 600; padding: 0 18px; }}
QWidget#signin QPushButton[scale="signin"]:hover {{ padding: 0 18px 2px 18px; }}   /* the words lift a pixel */
QWidget#signin QPushButton[scale="signin"]:pressed {{ padding: 1px 18px 0 18px; }}
QWidget#signin QPushButton[kind="secondary"][scale="signin"] {{ background: #151213;
  border: 1px solid rgba(255, 255, 255, 0.12); }}
QWidget#signin QPushButton[kind="secondary"][scale="signin"]:hover {{ background: #1B1718;
  border: 1px solid rgba(255, 255, 255, 0.20); }}
QWidget#signin QPushButton[kind="secondary"][scale="signin"]:pressed {{ background: #120F10; }}
QWidget#signin QPushButton[kind="accent-link"] {{ color: #FF5A5F; background: transparent; border: 0; padding: 0;
  min-height: 0; font-size: 14px; font-weight: 600; text-align: left; }}
QWidget#signin QPushButton[kind="accent-link"]:hover {{ color: #FF8A8E; }}
QWidget#signin QPushButton[kind="quiet-link"] {{ color: {COLORS['text']}; background: transparent; border: 0;
  padding: 0; min-height: 0; font-size: 13px; font-weight: 500; }}
QWidget#signin QPushButton[kind="back-link"] {{ color: {COLORS['secondary']}; background: transparent; border: 0;
  padding: 4px 6px; min-height: 19px; font-size: 14px; text-align: left; }}
QWidget#signin QPushButton[kind="back-link"]:hover {{ color: {COLORS['text']}; }}
QWidget#signin QPushButton#copyCode {{ background: #1F1A1B; border: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: 8px; min-height: 34px; max-height: 34px; padding: 0 12px; font-size: 14px; }}
QWidget#signin QPushButton#signinChoice {{ background: #151213; border: 1px solid rgba(255, 255, 255, 0.10);
  border-radius: 14px; padding: 0; text-align: left; min-height: 74px; max-height: 74px; }}
QWidget#signin QPushButton#signinChoice:hover {{ background: #1C1819; border: 1px solid rgba(255, 255, 255, 0.22); }}
QWidget#signin QPushButton#signinChoice:pressed {{ background: #120F10; }}
QWidget#signin QPushButton#pcRemove {{ background: transparent; border: 1px solid rgba(255, 255, 255, 0.16);
  border-radius: 8px; min-height: 30px; max-height: 30px; padding: 0 12px; font-size: 13px; }}
QWidget#signin QLineEdit[signin="true"] {{ min-height: 44px; max-height: 44px; border-radius: 10px;
  background: #161314; font-size: 15px; padding: 0 14px; }}
QWidget#signin QLineEdit[signin="true"]:focus {{ border: 1px solid #E5202E; }}
QWidget#signin QLineEdit[signin="true"][invalid="true"] {{ border: 1px solid #E5202E; }}
QWidget#signin QLineEdit[codeBox="true"] {{ min-height: 56px; max-height: 56px; min-width: 38px; max-width: 38px;
  border-radius: 10px; background: #161314; padding: 0; font-size: 24px; font-weight: 700; }}
QWidget#signin QLineEdit[codeBox="true"][invalid="true"] {{ border: 1px solid #E5202E; }}
QWidget#signin QLabel[role="signin-legal"] {{ color: {COLORS['secondary']}; font-size: 13px; }}
QWidget#signin QPushButton[kind="accent-link"]:disabled {{ color: {COLORS['secondary']}; font-weight: 500; }}
"""


def svg_pixmap(template, colour, size):
    return _render_svg(template.format(c=colour), size)


def text(words, role, wrap=True, name=None):
    widget = QLabel(words)
    widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        widget.setAccessibleName(name)
    return widget


def big_button(words, action, kind="primary", name=None):
    widget = QPushButton(words)
    widget.setProperty("kind", kind)
    widget.setProperty("scale", "signin")
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setAccessibleName(name or words)
    widget.setAutoDefault(False)
    widget.clicked.connect(action)
    return widget


def inline_link(target, words):
    """A link inside a paragraph, as the board draws them: white, semibold, no underline."""
    return (f'<a href="{target}" style="color: {COLORS["text"]}; font-weight: 600; text-decoration: none;">'
            f'{words}</a>')


def link(words, action, kind="accent-link", name=None):
    widget = QPushButton(words)
    widget.setProperty("kind", kind)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setAccessibleName(name or words)
    widget.setAutoDefault(False)
    widget.clicked.connect(action)
    widget.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return widget


def tile(template, size=52, glyph=24, colour="#FF5A5F"):
    widget = QLabel()
    widget.setObjectName("signinTile")
    widget.setFixedSize(size, size)
    widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
    widget.setPixmap(svg_pixmap(template, colour, glyph))
    return widget


def rule():
    line = QFrame()
    line.setObjectName("signinRule")
    line.setFixedHeight(1)
    return line


def clock_text(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def tabular(widget):
    """Digits of equal width, so a countdown doesn't move its words."""
    font = widget.font()
    try:
        font.setFeature(QFont.Tag("tnum"), 1)
    except (AttributeError, TypeError):
        pass
    widget.setFont(font)


def ago(when):
    """"today", "3 days ago" for an ISO time from the site, or ""."""
    try:
        then = datetime.fromisoformat((when or "").replace("Z", "+00:00"))
        days = (datetime.now(timezone.utc) - then).days
    except (ValueError, TypeError):
        return ""
    return "today" if days <= 0 else "yesterday" if days == 1 else f"{days} days ago"


def keep_code(words):
    """A code ("SV-AUTH-001", "K7QM-3XWP") never breaks at its dashes."""
    return words.replace("SV-AUTH-", f"SV{NBH}AUTH{NBH}")


def curly(words):
    """The registry's straight apostrophes as the screens print them."""
    return words.replace("'", "’")


# Pieces ------------------------------------------------------------------------------------------------
class StepMark(QWidget):
    """The setting-up mark: an empty ring, a turning arc (now), a green tick drawn in 160 ms, or a red cross."""

    def __init__(self, size=20):
        super().__init__()
        self.setFixedSize(size, size)
        self.state = "pending"
        self.angle = 0
        self.progress = 1.0
        self.tween = Tween(self, 1.0, TICK_MS)
        self.tween.changed.connect(self._step)
        self.turn = QTimer(self)
        self.turn.setInterval(33)
        self.turn.timeout.connect(self._turn)

    def set_state(self, state, animate=True):
        if state == self.state:
            return
        self.state = state
        self.setAccessibleName({"done": "Done", "now": "In progress", "failed": "Didn't work"}.get(state, "Not yet"))
        self._keep_turning()
        if state == "done" and animate:
            self.tween.stop()
            self.tween.value = self.progress = 0.0
            self.tween.target = 0.0
            self.tween.to(1.0)
        else:
            self.progress = 1.0
        self.update()

    def _keep_turning(self):
        """The arc turns only while it is "now" and on screen (polish: a hidden one ticked 30 times a second)."""
        if self.state == "now" and self.isVisible() and not reduces_motion():
            if not self.turn.isActive():
                self.turn.start()
        else:
            self.turn.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._keep_turning()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._keep_turning()

    def _step(self, value):
        self.progress = value
        self.update()

    def _turn(self):
        if not self.isVisible():
            self.turn.stop()
            return
        self.angle = (self.angle + 24) % 360
        self.update()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(self.width() / 20, self.height() / 20)   # drawn on a 20 px grid
        box = QRectF(1.5, 1.5, 17, 17)
        if self.state == "done":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["success"]))
            painter.drawEllipse(box)
            points = [QPointF(5.8, 10.4), QPointF(8.8, 13.4), QPointF(14.4, 7.4)]
            pen = QPen(QColor("#0B1A10"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                       Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            first = (points[1] - points[0])
            second = (points[2] - points[1])
            lengths = (abs(first.x()) * 1.414, ((second.x() ** 2 + second.y() ** 2) ** 0.5))
            left = sum(lengths) * self.progress
            for start, vector, length in ((points[0], first, lengths[0]), (points[1], second, lengths[1])):
                if left <= 0:
                    break
                share = min(1.0, left / length)
                painter.drawLine(start, start + vector * share)
                left -= length
            return
        if self.state == "failed":
            painter.drawPixmap(QRectF(0, 0, 20, 20), svg_pixmap(CROSS, "#F87171", self.width()), QRectF())
            return
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 70), 1.6))
        painter.drawEllipse(box)
        if self.state == "now":
            pen = QPen(QColor(COLORS["accentHighlight"]), 2.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(box, -self.angle * 16, 100 * 16)


class ErrorLine(QWidget):
    """The red line under a field: an alert mark and the words with their code; opens in 200 ms."""

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 6, 0, 0)
        row.setSpacing(6)
        mark = QLabel()
        mark.setPixmap(_render_svg(WARNING_TRIANGLE, 14))   # the board's warning triangle (design review 5)
        mark.setFixedSize(16, 18)
        mark.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.words = text("", "signin-error")
        self.words.setAccessibleName("Error")
        row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.words, 1)
        self.tween = Tween(self, 0.0, ERROR_OPEN_MS)
        self.tween.changed.connect(self._open)
        self.setMaximumHeight(0)
        self.hide()
        self.shown_text = ""

    def show_error(self, error, animate=True):
        if error is None:
            self.shown_text = ""
            self.tween.stop()
            self.tween.value = self.tween.target = 0.0
            self.setMaximumHeight(0)
            self.hide()
            return
        words = keep_code(error.line())
        if words == self.shown_text and self.isVisible():
            return
        self.shown_text = words
        self.words.setText(words)
        self.words.setAccessibleDescription(words)
        self.show()
        if animate:
            self.tween.value = self.tween.target = 0.0
            self.setMaximumHeight(0)
            self.tween.to(1.0)
        else:
            self._open(1.0)

    def _open(self, value):
        full = max(self.sizeHint().height(), self.heightForWidth(self.width()) if self.width() else 0)
        self.setMaximumHeight(16_777_215 if value >= 1.0 else round(full * value))


def short_address(address, most=38):
    """An address that fits one line: a long one keeps its start and its end."""
    return address if len(address) <= most else f"{address[:most // 2 - 1]}…{address[-most // 2:]}"


class FocusRing(QWidget):
    """The board's focused field: its red border plus a 3 px soft ring outside it, rgba(229, 32, 46, .18).
    Drawn by a sibling just under the field, 3 px larger all round; it shows only while the field has focus."""

    WIDTH = 3

    def __init__(self, field):
        super().__init__(field.parentWidget() or field)   # under the field's parent once it has one
        self.field = field
        field.ring = self
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        field.installEventFilter(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.ParentChange:
            self.setParent(watched.parentWidget())
        if kind in (QEvent.Type.FocusIn, QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show) and watched.hasFocus():
            self.place()
        elif kind in (QEvent.Type.FocusOut, QEvent.Type.Hide):
            self.hide()
        return False

    def place(self):
        if self.parentWidget() is not self.field.parentWidget():
            self.setParent(self.field.parentWidget())
        w = self.WIDTH
        self.setGeometry(self.field.geometry().adjusted(-w, -w, w, w))
        self.stackUnder(self.field)
        self.show()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(229, 32, 46, 46))
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 10 + self.WIDTH, 10 + self.WIDTH)
        inner = QPainterPath()
        inner.addRoundedRect(QRectF(self.rect()).adjusted(self.WIDTH, self.WIDTH, -self.WIDTH, -self.WIDTH), 10, 10)
        painter.drawPath(path.subtracted(inner))


class Shake(QObject):
    """One shake of a field: three softening swings (6, 4, 2 px) in 260 ms, then back in place."""

    KEYS = (0.0, 6.0, -6.0, 4.0, -4.0, 2.0, 0.0)

    def __init__(self, widget, then=None):
        super().__init__(widget)
        self.widget = widget
        self.then = then
        self.origin = None
        self.tween = Tween(self, 0.0, SHAKE_MS, curve=_linear)
        self.tween.changed.connect(self._move)
        self.tween.finished.connect(self._end)

    def start(self):
        self.tween.stop()
        self.origin = self.widget.pos()
        self.tween.value = self.tween.target = 0.0
        if reduces_motion():
            self._end()
            return
        self.tween.to(1.0)

    def offset(self, t):
        keys = self.KEYS
        at = max(0.0, min(1.0, t)) * (len(keys) - 1)
        index = min(int(at), len(keys) - 2)
        share = at - index
        return keys[index] + (keys[index + 1] - keys[index]) * share

    def _move(self, t):
        if self.origin is not None:
            self.widget.move(self.origin.x() + round(self.offset(t)), self.origin.y())

    def _end(self):
        if self.origin is not None:
            self.widget.move(self.origin)
        if self.then is not None:
            self.then()


def _linear():
    from PySide6.QtCore import QEasingCurve
    return QEasingCurve(QEasingCurve.Type.Linear)


def field(name, email=False):
    widget = QLineEdit()
    widget.setProperty("signin", True)
    widget.setAccessibleName(name)
    if email:
        widget.setInputMethodHints(Qt.InputMethodHint.ImhEmailCharactersOnly | Qt.InputMethodHint.ImhNoAutoUppercase)
    FocusRing(widget)
    return widget


def mark_invalid(widget, invalid):
    if bool(widget.property("invalid")) != invalid:
        widget.setProperty("invalid", invalid)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class CodeBox(QLineEdit):
    """One digit of the code field: digits only; Backspace goes back; a paste fills them all."""

    def __init__(self, boxes, index):
        super().__init__()
        self.boxes, self.index = boxes, index
        self.setProperty("codeBox", True)
        self.setMaxLength(1)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAccessibleName(f"Digit {index + 1} of {CODE_DIGITS}")
        self.setInputMethodHints(Qt.InputMethodHint.ImhDigitsOnly)
        self.pop = Tween(self, 1.0, DIGIT_POP_MS)
        self.pop.changed.connect(self._grow)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Paste):
            self.boxes.paste(QGuiApplication.clipboard().text())
            return
        key, typed = event.key(), event.text()
        if key == Qt.Key.Key_Backspace:
            if self.text():
                self.clear()
            else:
                self.boxes.step(self.index - 1, clear=True)
            return
        if key == Qt.Key.Key_Left:
            self.boxes.step(self.index - 1)
            return
        if key == Qt.Key.Key_Right:
            self.boxes.step(self.index + 1)
            return
        if len(typed) == 1 and typed.isdigit():
            self.boxes.put(self.index, typed)
            return
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab, Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            super().keyPressEvent(event)
        # anything else (letters, spaces) does nothing

    def show_digit(self, digit, animate=True):
        self.setText(digit)
        if animate and digit and not reduces_motion():
            self.pop.stop()
            self.pop.value = self.pop.target = 0.0
            self.pop.to(1.0)

    def _grow(self, t):
        import math
        font = self.font()
        font.setPixelSize(round(24 * (1 + 0.12 * math.sin(math.pi * max(0.0, min(1.0, t))))))
        self.setFont(font)


class CodeBoxes(QWidget):
    """The boxes for the code from the e-mail, in two halves as it shows it. The last digit sends it (``complete``);
    a wrong code shakes the row and empties it."""

    complete = Signal(str)

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.boxes = [CodeBox(self, index) for index in range(CODE_DIGITS)]
        row.addStretch(1)
        for index, box in enumerate(self.boxes):
            if index == CODE_DIGITS // 2:
                row.addSpacing(8)
            row.addWidget(box)
        row.addStretch(1)
        self.shake = Shake(self, then=self.clear)
        self._filling = []

    def code(self):
        return "".join(box.text() for box in self.boxes)

    def step(self, index, clear=False):
        index = max(0, min(CODE_DIGITS - 1, index))
        box = self.boxes[index]
        if clear:
            box.clear()
        box.setFocus(Qt.FocusReason.OtherFocusReason)

    def put(self, index, digit):
        self.boxes[index].show_digit(digit)
        if index + 1 < CODE_DIGITS:
            self.step(index + 1)
        self._check()

    def paste(self, words):
        digits = [ch for ch in words if ch.isdigit()][:CODE_DIGITS]
        if not digits:
            return
        self._filling = list(enumerate(digits))
        for box in self.boxes:
            box.clear()
        if reduces_motion():
            for index, digit in self._filling:
                self.boxes[index].show_digit(digit, animate=False)
            self._filling = []
            self.step(len(digits))
            self._check()
            return
        self._fill_next()

    def _fill_next(self):
        if not self._filling:
            return
        index, digit = self._filling.pop(0)
        self.boxes[index].show_digit(digit)
        if self._filling:
            QTimer.singleShot(PASTE_STEP_MS, self, self._fill_next)
        else:
            self.step(index + 1)
            self._check()

    def _check(self):
        code = self.code()
        if len(code) == CODE_DIGITS:
            self.complete.emit(code)

    def wrong(self):
        """The code wasn't right: a shake (260 ms), then the boxes empty and the first takes the focus."""
        for box in self.boxes:
            mark_invalid(box, True)
        self.shake.start()

    def clear(self):
        for box in self.boxes:
            box.clear()
            mark_invalid(box, False)
        self.step(0)

    def set_enabled(self, on):
        for box in self.boxes:
            box.setReadOnly(not on)


class Runner(QObject):
    """``run(work, done)``: ``work`` on a worker thread, ``done(result, error)`` back on the UI thread."""

    _done = Signal(object, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sharever-account")
        self._done.connect(lambda done, result, error: done(result, error))

    def __call__(self, work, done):
        def job():
            try:
                result, error = work(), None
            except Exception as caught:   # noqa: BLE001 - every failure goes back as an answer
                result, error = None, caught
            self._done.emit(done, result, error)

        self.worker.submit(job)

    def close(self):
        self.worker.shutdown(wait=False, cancel_futures=True)


def qt_after(parent):
    """``after(seconds, callback)`` on Qt timers, returning a cancel function."""
    def after(seconds, callback):
        timer = QTimer(parent)
        timer.setSingleShot(True)
        timer.timeout.connect(callback)
        timer.timeout.connect(timer.deleteLater)
        timer.start(max(0, round(seconds * 1000)))

        def cancel():
            import shiboken6
            if shiboken6.isValid(timer):
                timer.stop()
                timer.deleteLater()

        return cancel
    return after


# The screen --------------------------------------------------------------------------------------------
class Choice(QPushButton):
    """A way in, as one wide button: its icon, what it is and one line about it."""

    def __init__(self, template, title, line, action):
        super().__init__()
        self.setObjectName("signinChoice")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoDefault(False)
        self.setAccessibleName(title)
        self.setAccessibleDescription(line)
        self.clicked.connect(action)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 0, 16, 0)
        row.setSpacing(14)
        row.addWidget(tile(template, 44, 22))
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addStretch(1)
        words.addWidget(text(title, "signin-card-title", wrap=False))
        words.addWidget(text(line, "signin-small", wrap=False))
        words.addStretch(1)
        row.addLayout(words, 1)
        arrow = QLabel()
        arrow.setPixmap(icon_pixmap("Chevron", "secondary", 14))
        row.addWidget(arrow)
        for child in self.findChildren(QLabel):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class NameField(QLineEdit):
    """The name being picked: what can't be in a name never appears (é becomes e, a space an underscore)."""

    def __init__(self, on_page=True):
        super().__init__()
        self.setProperty("signin", on_page)   # False: in a dialog, which draws its own fields
        self.setAccessibleName("Your name")
        self.setPlaceholderText("Your name")
        self.setMaxLength(NAME_MAX * 2)   # room for what tidying makes shorter; the name itself stops at NAME_MAX
        self.textEdited.connect(self._tidy)
        if on_page:
            FocusRing(self)

    def _tidy(self, words):
        tidy = tidy_name(words)
        if tidy != words:
            at = len(tidy_name(words[:self.cursorPosition()]))
            self.setText(tidy)
            self.setCursorPosition(at)


class SignInScreen(QWidget):
    """Everything under the top bar while Connect has no key for this PC."""

    help_requested = Signal()
    PAGE_OF = {WELCOME: "welcome", EXISTING: "existing", OTHER_PC: "other_pc", EMAIL: "email", CODE: "code",
               SETTING_UP: "setting_up", TEN_PCS: "ten_pcs", USERNAME: "username", BROWSER: "browser",
               STOPPED: "stopped"}

    def __init__(self, flow, version, device_name, parent=None):
        super().__init__(parent)
        self.setObjectName("signin")
        self.setStyleSheet(STYLE)
        self.flow = flow
        self.device_name = device_name
        self.page_name = None
        self.cover = None
        self.fade = None
        self.pending = None
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.left = QWidget()
        left = QVBoxLayout(self.left)
        left.setContentsMargins(0, 0, 0, 24)
        left.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(46, 34, 0, 0)
        self.back = link("Back", self.back_one, "back-link", "Back")
        self.back.setIcon(QIcon(_render_svg(CHEVRON_LEFT, 14)))   # the board: a 14 px chevron, muted (review 7)
        self.back.setIconSize(QSize(14 + 6, 14))
        top.addWidget(self.back)
        top.addStretch(1)
        left.addLayout(top)
        left.addStretch(1)
        self.forms = FitStack()
        self.forms.setFixedWidth(FORM_WIDTH + 2 * GLOW)
        # 21 Dec (the owner): the forms sit on a card, centred, the cursor's glow behind it (CursorGlow).
        self.frame = CardFrame()
        self.frame.setObjectName("signinFrame")
        self.frame.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)
        framed = QVBoxLayout(self.frame)
        framed.setContentsMargins(FRAME_PAD - GLOW, FRAME_PAD, FRAME_PAD - GLOW, FRAME_PAD)
        framed.addWidget(self.forms)
        holder = QHBoxLayout()
        holder.addStretch(1)
        holder.addWidget(self.frame)
        holder.addStretch(1)
        left.addLayout(holder)
        left.addStretch(1)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(4)
        foot.addStretch(1)
        self.version = text(f"Early test · v{version} ·", "signin-small", wrap=False)
        foot.addWidget(self.version)
        self.help = link("Need help?", self.help_requested.emit, "quiet-link")
        foot.addWidget(self.help)
        foot.addStretch(1)
        left.addLayout(foot)
        # On a small laptop's window the form is taller than the room under the top bar: it scrolls, nothing is squeezed.
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.left)
        self.scroll.viewport().setAutoFillBackground(False)
        self.left.setAutoFillBackground(False)
        SmoothScroll(self.scroll)
        outer.addWidget(self.scroll, 1)

        self.pages = {}
        self.build_welcome()
        self.build_existing()
        self.build_other_pc()
        self.build_email()
        self.build_code()
        self.build_setting_up()
        self.build_ten_pcs()
        self.build_username()
        self.build_browser()
        self.build_stopped()
        for name, page in self.pages.items():
            page.setObjectName(f"page-{name}")
            column = page.layout()
            column.insertStretch(0, 1)   # each form sits in the middle of the column, whatever its height
            column.addStretch(1)
            self.forms.addWidget(page)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.back_one,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.tick = QTimer(self)
        self.tick.setInterval(1000)
        self.tick.timeout.connect(self.refresh_clocks)
        self.glow = CursorGlow(self)
        self.stagger = []
        self.staggered = False
        self._shown_error = None
        self.refresh(animate=False)

    def back_one(self):
        return bool(self.flow.back())

    # Building ---------------------------------------------------------------------------------------
    def page(self, name):
        widget = QWidget()
        column = QVBoxLayout(widget)
        column.setContentsMargins(GLOW, 0, GLOW, 0)
        column.setSpacing(0)
        self.pages[name] = widget
        return widget, column

    @staticmethod
    def heading(column, title, line="", top=None, below=28):
        """The page's title, the one line under it, and ``top`` (a logo or a mark) over them, all centred."""
        centre = Qt.AlignmentFlag.AlignHCenter
        if top is not None:
            column.addWidget(top, 0, centre)
            column.addSpacing(24)
        head = text(title, "signin-title")
        head.setAlignment(centre)
        column.addWidget(head)
        sub = text(line, "signin-sub")
        sub.setAlignment(centre)
        if line:
            column.addSpacing(10)
            column.addWidget(sub)
        column.addSpacing(below)
        return head, sub

    @staticmethod
    def centred(column, widget):
        column.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)

    def name_form(self, column, button, submit):
        """The one name field with its line, a free name to take instead, and the page's button."""
        name = NameField()
        name.textEdited.connect(lambda *_: self.flow.edited())
        name.returnPressed.connect(submit)
        column.addWidget(name)
        line = ErrorLine()
        column.addWidget(line)
        column.addSpacing(16)
        press = big_button(button, submit)
        column.addWidget(press)
        return name, line, press

    def build_welcome(self):
        page, column = self.page("welcome")
        logo = QLabel()
        logo.setFixedSize(64, 64)
        logo.setPixmap(_render_svg((ASSETS / "sharever-icon.svg").read_text(encoding="utf-8"), 64))
        logo.setAccessibleName("Sharever")
        self.heading(column, WELCOME_TITLE, WELCOME_TEXT, logo)
        self.name, self.name_error, self.start = self.name_form(column, "Start", self.submit_name)
        self.free_name = link("", self.take_free_name)
        self.free_name.setStyleSheet("margin-top: 8px;")
        column.insertWidget(column.indexOf(self.start) - 1, self.free_name)
        column.addSpacing(14)
        self.legal = self.legal_line("By starting")
        column.addWidget(self.legal)
        self.offline = QWidget()
        row = QHBoxLayout(self.offline)
        row.setContentsMargins(0, 18, 0, 0)
        row.setSpacing(8)
        row.addStretch(1)
        row.addWidget(Spinner(self.offline))
        self.offline_line = text("", "signin-small", wrap=False)
        tabular(self.offline_line)
        row.addWidget(self.offline_line)
        row.addStretch(1)
        column.addWidget(self.offline)
        column.addSpacing(22)
        self.existing = link("Already have an account?", self.flow.open_existing, "quiet-link")
        self.centred(column, self.existing)

    def legal_line(self, doing):
        line = text("", "signin-legal")
        line.setTextFormat(Qt.TextFormat.RichText)
        line.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        line.setText(f"{doing} you agree to the " + inline_link("terms", "Terms") + " and "
                     + inline_link("privacy", "Privacy&nbsp;Policy") + ".")
        line.linkActivated.connect(
            lambda target: self.flow.open_terms() if target == "terms" else self.flow.open_privacy())
        return line

    def build_existing(self):
        page, column = self.page("existing")
        self.banner = QFrame()
        self.banner.setObjectName("signinCard")
        banner = QHBoxLayout(self.banner)
        banner.setContentsMargins(16, 14, 16, 14)
        banner.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(icon_pixmap("Info", "secondary", 15))
        mark.setFixedSize(16, 18)
        banner.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        self.banner_words = text("", "signin-small")
        self.banner_words.setStyleSheet(f"color: {COLORS['text']};")
        banner.addWidget(self.banner_words, 1)
        column.addWidget(self.banner)
        self.banner_gap = QWidget()
        self.banner_gap.setFixedHeight(24)
        column.addWidget(self.banner_gap)
        self.existing_title, self.existing_words = self.heading(column, "Welcome back", "…")
        self.google_only = big_button("Continue with Google", self.flow.google_route)
        column.addWidget(self.google_only)
        self.other_pc = Choice(PCS, "Use your other PC", "Type a short code there", self.flow.use_other_pc)
        column.addWidget(self.other_pc)
        self.choices_gap = QWidget()
        self.choices_gap.setFixedHeight(10)
        column.addWidget(self.choices_gap)
        self.use_email = Choice(MAIL, "Use your backup e-mail", "Get a code there", self.flow.open_email)
        column.addWidget(self.use_email)
        self.existing_error = ErrorLine()
        column.addWidget(self.existing_error)
        self.google_legal = self.legal_line("By continuing")   # the website's page doesn't say it
        self.google_legal.setContentsMargins(0, 14, 0, 0)
        column.addWidget(self.google_legal)
        self.links_gap = QWidget()
        self.links_gap.setFixedHeight(20)
        column.addWidget(self.links_gap)
        self.google = link("Use Google instead", self.flow.google_route, "quiet-link")
        self.centred(column, self.google)
        self.neither = only = text(NEITHER, "signin-legal")
        only.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        only.setContentsMargins(0, 18, 0, 0)
        column.addWidget(only)

    def code_card(self):
        """The big code with Copy, and the label that shows it."""
        card = QFrame()
        card.setObjectName("signinCard")
        row = QHBoxLayout(card)
        row.setContentsMargins(18, 10, 10, 10)
        label = QLabel("")
        label.setProperty("role", "signin-code")
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        mono = QFont(label.font())
        mono.setFamilies(["Geist Mono", "Consolas"])
        mono.setStyleHint(QFont.StyleHint.Monospace)
        label.setFont(mono)
        row.addWidget(label, 1)
        copy = QPushButton("Copy")
        copy.setObjectName("copyCode")
        copy.setCursor(Qt.CursorShape.PointingHandCursor)
        copy.setIcon(QPixmap(icon_pixmap("Copy", "text", 14)))
        copy.setAutoDefault(False)
        copy.clicked.connect(lambda: self.copy_words(copy, self.flow.code or "", "Copy"))
        row.addWidget(copy)
        return card, label

    def waiting_row(self, page, words):
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addStretch(1)
        row.addWidget(Spinner(page))
        row.addWidget(text(words, "signin-small", wrap=False))
        row.addStretch(1)
        return holder

    def build_other_pc(self):
        page, column = self.page("other_pc")
        self.heading(column, "Type this on your other PC", "Settings › Account › PCs › Add a PC")
        self.pc_card, self.pc_code = self.code_card()
        column.addWidget(self.pc_card)
        column.addSpacing(20)
        self.pc_waiting = self.waiting_row(page, "Waiting for your other PC…")
        column.addWidget(self.pc_waiting)
        self.pc_error = ErrorLine()
        column.addWidget(self.pc_error)
        self.pc_gap = QWidget()
        self.pc_gap.setFixedHeight(16)
        column.addWidget(self.pc_gap)
        self.pc_retry = big_button("Try again", self.flow.try_again)
        column.addWidget(self.pc_retry)

    def build_email(self):
        page, column = self.page("email")
        self.heading(column, "Your backup e-mail", "A code goes there.")
        self.email = field("E-mail", email=True)
        self.email.setPlaceholderText("you@example.com")
        self.email.textEdited.connect(lambda *_: self.flow.edited())
        self.email.returnPressed.connect(self.submit_email)
        column.addWidget(self.email)
        self.email_error = ErrorLine()
        column.addWidget(self.email_error)
        column.addSpacing(16)
        self.send_code = big_button("Send code", self.submit_email)
        column.addWidget(self.send_code)

    def build_code(self):
        page, column = self.page("code")
        _title, self.code_words = self.heading(column, "Check your e-mail", "…")
        self.code_boxes = CodeBoxes()
        self.code_boxes.complete.connect(self.flow.submit_code)
        column.addWidget(self.code_boxes)
        self.code_error = ErrorLine()
        column.addWidget(self.code_error)
        column.addSpacing(18)
        self.code_note = text("", "signin-small")
        self.code_note.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.code_note)
        self.code_checking = self.waiting_row(page, "Checking…")
        column.addWidget(self.code_checking)
        column.addSpacing(10)
        self.resend = link("Send a new code", self.flow.resend)
        tabular(self.resend)
        self.centred(column, self.resend)

    def build_setting_up(self):
        page, column = self.page("setting_up")
        self.mark = StepMark(64)
        self.setup_title, _ = self.heading(column, "Setting up this PC…", top=self.mark, below=8)
        self.slow = text("This is taking longer than usual. Connect keeps trying.", "signin-small")
        self.slow.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.slow)
        self.setup_error = ErrorLine()
        column.addWidget(self.setup_error)
        self.setup_retry = big_button("Try again", self.flow.try_again)
        self.setup_gap = QWidget()
        self.setup_gap.setFixedHeight(18)
        column.addWidget(self.setup_gap)
        column.addWidget(self.setup_retry)
        self.cancel_gap = QWidget()
        self.cancel_gap.setFixedHeight(8)
        column.addWidget(self.cancel_gap)
        self.setup_cancel = link("Cancel", self.flow.back)
        self.centred(column, self.setup_cancel)

    def build_ten_pcs(self):
        page, column = self.page("ten_pcs")
        self.heading(column, "Remove a PC first", "Your account already has 10.")
        self.pc_list = QVBoxLayout()
        self.pc_list.setSpacing(6)
        column.addLayout(self.pc_list)
        self.pcs_error = ErrorLine()
        column.addWidget(self.pcs_error)
        self.pcs_shown = ()

    def fill_pcs(self):
        if self.pcs_shown == self.flow.pcs:
            return
        self.pcs_shown = self.flow.pcs
        while self.pc_list.count():
            old = widget_at(self.pc_list, 0)
            self.pc_list.takeAt(0)
            if old is not None:
                old.hide()
                old.deleteLater()
        for pc in self.pcs_shown:
            card = QFrame()
            card.setObjectName("signinCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 8, 8, 8)
            row.setSpacing(10)
            words = QVBoxLayout()
            words.setSpacing(0)
            words.addWidget(text(pc.name, "signin-row", wrap=False))
            seen = ago(pc.last_seen)
            if seen:
                words.addWidget(text(f"Last online {seen}", "signin-small", wrap=False))
            row.addLayout(words, 1)
            remove = QPushButton("Remove")
            remove.setObjectName("pcRemove")
            remove.setCursor(Qt.CursorShape.PointingHandCursor)
            remove.setAutoDefault(False)
            remove.setAccessibleName(f"Remove {pc.name}")
            remove.clicked.connect(lambda _=False, pc=pc, button=remove: self.remove_pc(pc, button))
            row.addWidget(remove)
            self.pc_list.addWidget(card)

    def remove_pc(self, pc, button):
        """Two presses: the first asks, on the button itself."""
        if button.text() == "Remove":
            button.setText("Yes, remove")
            return
        self.flow.remove_and_enter(pc.device_id)

    def build_username(self):
        page, column = self.page("username")
        self.heading(column, "Pick a name", "Friends find you by it.")
        self.username, self.username_error, self.username_button = self.name_form(column, "Continue",
                                                                                  self.submit_username)

    def build_browser(self):
        page, column = self.page("browser")
        self.heading(column, "Finish in your browser", "Sign in with Google there and press “Yes, add it”.")
        card, self.code = self.code_card()
        column.addWidget(card)
        column.addSpacing(20)
        self.browser_waiting = self.waiting_row(page, "Waiting for your browser…")
        column.addWidget(self.browser_waiting)
        self.browser_failed = text(keep_code(error_registry.show("SV-AUTH-025").line()), "signin-error")
        column.addWidget(self.browser_failed)
        column.addSpacing(18)
        self.open_again = big_button("Open the page again", self.flow.open_page_again, "secondary")
        column.addWidget(self.open_again)
        self.copy_gap = QWidget()
        self.copy_gap.setFixedHeight(10)
        column.addWidget(self.copy_gap)
        self.copy_address = big_button("Copy address", lambda: self.copy_words(
            self.copy_address, self.flow.approve_url(), "Copy address"), "secondary")
        column.addWidget(self.copy_address)

    def build_stopped(self):
        page, column = self.page("stopped")
        self.stopped_title, self.stopped_words = self.heading(column, "…", "…", tile(HOURGLASS))
        self.stopped_button = big_button("Try again", self.flow.try_again)
        column.addWidget(self.stopped_button)

    # Showing ----------------------------------------------------------------------------------------
    def refresh(self, animate=True):
        flow = self.flow
        name = self.PAGE_OF[flow.screen]
        self.fill(animate and name == self.page_name)
        if name != self.page_name:
            leaving, self.page_name = self.page_name, name
            if name in ("code", "email"):
                self.code_boxes.clear()
            self.switch(self.pages[name], animate and leaving is not None)
        steps = (OTHER_PC, EMAIL, CODE, TEN_PCS, BROWSER, STOPPED) + (() if flow.names is False else (EXISTING,))
        failed = flow.screen == SETTING_UP and flow.error is not None and not flow.device.has_key
        self.back.setVisible(flow.screen in steps or failed)
        self.back.setEnabled(not flow.busy)
        if flow.reachable is False and flow.screen == WELCOME:
            if not self.tick.isActive():
                self.tick.start()
        else:
            self.tick.stop()

    def fill(self, animate):
        flow, error = self.flow, self.flow.error
        self.refresh_clocks()
        self.offline.setVisible(flow.reachable is False)
        free = flow.suggestion if flow.screen == WELCOME else ""
        self.free_name.setText(f"Use {free}")
        self.free_name.setVisible(bool(free))
        for button, words, doing in ((self.start, "Start", "Starting…"), (self.username_button, "Continue", "Saving…"),
                                     (self.send_code, "Send code", "Sending…")):
            button.setText(doing if flow.busy else words)
            button.setEnabled(not flow.busy)
            update_busy(button)
        for widget in (self.name, self.username, self.email):
            widget.setReadOnly(flow.busy)
        self.existing.setEnabled(not flow.busy)
        for button in (self.other_pc, self.use_email, self.google):
            button.setEnabled(not flow.busy)
        soon = flow.names is False   # accounts by name aren't switched on at sharever.app yet
        self.existing_title.setText("Sign in with Google" if soon else "Welcome back")
        self.existing_words.setText("For now. Signing in with only a name comes soon.")
        for widget in (self.existing_words, self.google_only, self.google_legal):
            widget.setVisible(soon)
        for widget in (self.other_pc, self.choices_gap, self.use_email, self.links_gap, self.google, self.neither):
            widget.setVisible(not soon)
        self.neither.setText(NEITHER_YET if flow.locked else NEITHER)
        self.google_only.setEnabled(not flow.busy)
        self.banner.setVisible(bool(flow.banner))
        self.banner_gap.setVisible(bool(flow.banner))
        self.banner_words.setText(curly(flow.banner or ""))
        self.pc_code.setText(flow.code or "········")
        self.pc_waiting.setVisible(error is None)
        self.pc_card.setVisible(bool(flow.code) or error is None)   # no code came: nothing to type or copy
        self.pc_retry.setVisible(error is not None)
        self.pc_gap.setVisible(error is not None)
        self.code.setText(flow.code or "")
        self.browser_failed.setVisible(flow.open_failed)
        self.browser_waiting.setVisible(not flow.open_failed)
        self.copy_address.setVisible(flow.open_failed)
        self.copy_gap.setVisible(flow.open_failed)
        self.code_words.setText(f"If {short_address(flow.email)} opens an account, its code is there in a minute.")
        self.code_note.setText(flow.note)
        self.code_note.setVisible(bool(flow.note) and not flow.busy)
        self.code_checking.setVisible(flow.busy)
        left = flow.seconds_to_resend()
        self.resend.setText(f"Send a new code in {clock_text(left)}" if left else "Send a new code")
        self.resend.setEnabled(not left and not flow.busy)
        self.code_boxes.set_enabled(not flow.busy)
        self.fill_pcs()
        for index in range(self.pc_list.count()):
            widget_at(self.pc_list, index).setEnabled(not flow.busy)
        failed = flow.screen == SETTING_UP and error is not None
        if flow.screen == SETTING_UP:
            self.mark.set_state("failed" if failed else "done" if flow.ready else "now", animate)
        self.setup_title.setText("That didn’t work" if failed else "Ready" if flow.ready else "Setting up this PC…")
        self.slow.setVisible(flow.slow and not failed)
        for widget in (self.cancel_gap, self.setup_cancel):
            widget.setVisible(flow.slow and not failed and not flow.device.has_key)
        self.setup_retry.setVisible(failed)
        self.setup_gap.setVisible(failed)
        if flow.screen == STOPPED and error is not None:
            shown = error_registry.entry(error.code)
            self.stopped_title.setText(curly(shown.title.rstrip(".")))
            self.stopped_words.setText(curly(shown.body))
        self.show_error(error, animate)

    def show_error(self, error, animate):
        """The one error a page shows: its field shakes, then the line opens under it."""
        fields = {"welcome": (self.name, self.name_error), "username": (self.username, self.username_error),
                  "email": (self.email, self.email_error), "code": (self.code_boxes, self.code_error),
                  "existing": (None, self.existing_error), "other_pc": (None, self.pc_error),
                  "setting_up": (None, self.setup_error), "ten_pcs": (None, self.pcs_error)}
        page = self.PAGE_OF[self.flow.screen]
        for name, (widget, line) in fields.items():
            if name != page or error is None:
                line.show_error(None)
                if isinstance(widget, QLineEdit):
                    mark_invalid(widget, False)
        previous, self._shown_error = self._shown_error, error
        if error is None or error is previous or page not in fields:
            return
        widget, line = fields[page]
        if page == "code":
            if error.code == "SV-AUTH-013" and animate:
                self.code_boxes.wrong()   # shakes, then empties for the next try
            else:
                self.code_boxes.clear()
        elif widget is not None:
            mark_invalid(widget, bool(error.field))
            if error.field and animate:
                Shake(widget, then=lambda: line.show_error(self.flow.error, True)).start()
                widget.setFocus(Qt.FocusReason.OtherFocusReason)
                return
        line.show_error(error, animate)

    def refresh_clocks(self):
        seconds = self.flow.seconds_to_retry()
        self.offline_line.setText("Can’t reach Sharever. Trying again" + (
            "…" if seconds in (None, 0) else f" in {seconds} second{'s' if seconds != 1 else ''}"))

    # Pressing ---------------------------------------------------------------------------------------
    def submit_name(self):
        self.flow.submit_name(self.name.text())

    def take_free_name(self):
        self.name.setText(self.flow.suggestion)
        self.submit_name()

    def submit_username(self):
        self.flow.submit_username(self.username.text())

    def submit_email(self):
        self.flow.submit_email(self.email.text())

    def copy_words(self, button, words, label):
        QGuiApplication.clipboard().setText(words)
        button.setText("Copied")
        QTimer.singleShot(1600, button, lambda: button.setText(label))

    # Focus ------------------------------------------------------------------------------------------
    def focus_first(self):
        """The page's field; on a page without one, the screen itself, so that Enter (its main button) and Esc still
        work while no button shows a keyboard highlight (mouse first, the owner, build11)."""
        target = {"welcome": self.name, "username": self.username, "email": self.email}.get(self.page_name)
        if target is not None:
            target.setFocus(Qt.FocusReason.OtherFocusReason)
            target.end(False)
        elif self.page_name == "code":
            self.code_boxes.step(len(self.code_boxes.code()))
        else:
            self.setFocus(Qt.FocusReason.OtherFocusReason)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            main = {"other_pc": self.pc_retry, "setting_up": self.setup_retry,
                    "stopped": self.stopped_button}.get(self.page_name)
            if main is not None and main.isVisible() and main.isEnabled():
                main.click()
                return
        super().keyPressEvent(event)

    # Motion -----------------------------------------------------------------------------------------
    def switch(self, page, animate):
        """The form fades out (70 ms) to the background, the next one fades in (150 ms). Nothing slides."""
        if self.fade is not None:
            self.fade.stop()
            self.fade = None
            self._uncover()
        if not animate or reduces_motion() or backdrop_of(self) is None or not self.isVisible():
            self.forms.setCurrentWidget(page)
            SmoothScroll.to_top(self.scroll)
            self.focus_first()
            return
        self.cover = FadeCover(self.forms, colour=FRAME_COLOUR)   # the card's own colour, flat
        self.cover.set_level(0.0)
        self.pending = page
        self.fade = Tween(self, 0.0, OUT_MS, curve=_ease_in)
        self.fade.changed.connect(self.cover.set_level)
        self.fade.finished.connect(self._faded_out)
        self.fade.to(1.0)

    def _faded_out(self):
        if self.pending is None:
            return
        self.forms.setCurrentWidget(self.pending)
        SmoothScroll.to_top(self.scroll)
        self.pending = None
        self.focus_first()
        self.fade = Tween(self, 1.0, IN_MS, curve=soft_ease)
        self.fade.changed.connect(self.cover.set_level)
        self.fade.finished.connect(self._uncover)
        self.fade.to(0.0)

    def _uncover(self):
        if self.cover is not None:
            self.cover.hide()
            self.cover.deleteLater()
            self.cover = None
        self.fade = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.cover is not None:
            self.cover.follow()

    @ends_painters
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(PAGE_COLOUR))
        self.glow.paint(painter, event.rect())   # under the card: never over the words
        painter.end()

    def showEvent(self, event):
        super().showEvent(event)
        self.glow.watch(True)
        if not self.staggered:
            self.staggered = True
            self.come_up()

    def come_up(self):
        """The first form's rows fade up one after another (~300 ms all told); each row is covered by the card's
        own colour that clears, so nothing moves and the layout never jumps."""
        page = self.forms.currentWidget()
        if page is None or reduces_motion():
            return
        rows = [widget_at(page.layout(), i) for i in range(page.layout().count())]
        rows = [row for row in rows if row is not None and not row.isHidden()]
        if not rows:
            return
        gap = (STAGGER_MS - STAGGER_ROW_MS) / max(1, len(rows) - 1)
        from ..frame_clock import ClockAnimation
        for index, row in enumerate(rows):
            cover = FadeCover(row, colour=FRAME_COLOUR)
            run = ClockAnimation(cover)
            run.setStartValue(1.0)
            run.setEndValue(0.0)
            run.setDuration(STAGGER_ROW_MS)
            run.setEasingCurve(soft_ease())
            run.valueChanged.connect(cover.set_level)
            run.finished.connect(lambda c=cover: self._came_up(c))
            self.stagger.append(cover)
            QTimer.singleShot(round(index * gap), cover, run.start)

    def _came_up(self, cover):
        if cover in self.stagger:
            self.stagger.remove(cover)
        cover.hide()
        cover.deleteLater()

    def hideEvent(self, event):
        self.glow.watch(False)
        super().hideEvent(event)


class CardFrame(QFrame):
    """The card the forms sit on: exactly its form plus padding tall (a plain QFrame asked for more)."""

    def sizeHint(self):   # noqa: N802 - Qt's name
        return self.layout().sizeHint() if self.layout() is not None else super().sizeHint()

    def minimumSizeHint(self):   # noqa: N802
        if self.layout() is None:
            return super().minimumSizeHint()
        return self.layout().minimumSize() + QSize(2, 2)   # and its own 1 px border


class FitStack(QStackedWidget):
    """The forms' stack as tall as the form showing (not the tallest one), so the card hugs each form; it takes
    its new height while the fade-through has the form covered."""

    def __init__(self):
        super().__init__()
        from PySide6.QtWidgets import QLayout
        self.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)   # not the tallest form's minimum
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)   # never taller than the form
        self.currentChanged.connect(lambda _: self.updateGeometry())

    def sizeHint(self):   # noqa: N802 - Qt's name
        # The form's height at the card's width: its own hint guesses extra lines for wrapped words (empty bands).
        return self.minimumSizeHint() if self.currentWidget() is not None else super().sizeHint()

    def hasHeightForWidth(self):   # noqa: N802
        return False   # Qt's own answer is the tallest form of all, not the one showing

    def minimumSizeHint(self):   # noqa: N802
        """What the form showing really needs at the card's width: a smaller window scrolls (SignInScreen.scroll). The
        labels' own minimums know nothing of their wrapped lines, and the buttons lay on top of each other."""
        page = self.currentWidget()
        if page is None or page.layout() is None:
            return super().minimumSizeHint()
        width = FORM_WIDTH + 2 * GLOW
        return QSize(width, page.layout().totalHeightForWidth(width) if page.layout().hasHeightForWidth()
                     else page.minimumSizeHint().height())


class CursorGlow(QObject):
    """A soft red light that trails the cursor over the sign-in page (21 Dec, the owner). Drawn under the card, so
    never over the words; faint; it trails a little and fades out when the cursor leaves the window.

    Cheap by design: one radial-gradient picture drawn once per size and pixel ratio, each step repaints only
    the rectangle the light left and the one it moved to, and the motion runs on the display-rate clock
    (frame_clock), idle while the cursor is still."""

    def __init__(self, screen):
        super().__init__(screen)
        from ..frame_clock import ClockAnimation
        self.screen = screen
        self.at = QPointF(-10000, -10000)    # where the light is (screen coordinates)
        self.start = QPointF(self.at)
        self.goal = QPointF(self.at)
        self.level = 0.0                     # 0 gone, 1 full (GLOW_PEAK)
        self.level_from = 0.0
        self.level_to = 0.0
        self.picture = None
        self.watching = False
        self.follow = ClockAnimation(self)
        self.follow.setStartValue(0.0)
        self.follow.setEndValue(1.0)
        self.follow.setDuration(GLOW_FOLLOW_MS)
        from PySide6.QtCore import QEasingCurve
        self.follow.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutCubic))
        self.follow.valueChanged.connect(self._followed)
        self.fade = ClockAnimation(self)
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.fade.setDuration(GLOW_FADE_MS)
        self.fade.valueChanged.connect(self._faded)

    def watch(self, on):
        """The window's own mouse moves and leaves, read at the application (a child under the cursor would
        take them from the page) while the sign-in page shows."""
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None or on == self.watching:
            return
        self.watching = on
        if on:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
            self.fade_to(0.0, animate=False)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.MouseMove and hasattr(event, "globalPosition"):
            window = self.screen.window().windowHandle()
            if watched is window:
                self.point_at(self.screen.mapFromGlobal(event.globalPosition()))
        elif kind == QEvent.Type.Leave and watched is self.screen.window().windowHandle():
            self.fade_to(0.0)
        return False

    def point_at(self, point):
        point = QPointF(point)
        if not QRectF(self.screen.rect()).contains(point):
            self.fade_to(0.0)
            return
        if reduces_motion():
            self._move(point)
        else:
            if self.level <= 0.0 and self.level_to <= 0.0:   # it lights up where the cursor is, not flying in
                self._move(point)
            self.start, self.goal = QPointF(self.at), point
            self.follow.stop()
            self.follow.start()
        self.fade_to(1.0)

    def fade_to(self, level, animate=True):
        if self.level_to == level and (self.fade.state() == self.fade.State.Running or self.level == level):
            return
        self.level_from, self.level_to = self.level, level
        self.fade.stop()
        if not animate or reduces_motion():
            self._faded(1.0)
        else:
            self.fade.start()

    def _followed(self, step):
        step = float(step)
        self._move(QPointF(self.start.x() + (self.goal.x() - self.start.x()) * step,
                           self.start.y() + (self.goal.y() - self.start.y()) * step))

    def _faded(self, step):
        level = self.level_from + (self.level_to - self.level_from) * float(step)
        if level != self.level:
            self.level = level
            self.screen.update(self.area(self.at))

    def _move(self, point):
        if point == self.at:
            return
        before = self.area(self.at)
        self.at = QPointF(point)
        if self.level > 0.0:
            from PySide6.QtGui import QRegion
            self.screen.update(QRegion(before).united(QRegion(self.area(self.at))))   # where it was and is now

    def area(self, point):
        r = GLOW_RADIUS + 1
        return QRectF(point.x() - r, point.y() - r, 2 * r, 2 * r).toAlignedRect()

    @ends_painters
    def light(self, ratio):
        """The light's picture at this pixel ratio, drawn once: the page's own colour with the light on it, painted
        at 16 bits a channel and dithered (a faint gradient on near-black otherwise shows rings), so it is opaque
        and lands 1:1 on the screen's pixels."""
        if self.picture is None or self.picture.devicePixelRatio() != ratio:
            from PySide6.QtGui import QImage, QRadialGradient
            from ..theme import dither
            side = round(2 * GLOW_RADIUS * ratio)
            image = QImage(side, side, QImage.Format.Format_RGBX64)
            image.fill(QColor(PAGE_COLOUR))
            gradient = QRadialGradient(QPointF(side / 2, side / 2), side / 2)
            red = QColor(COLORS["accent"])
            for stop, alpha in ((0.0, GLOW_PEAK), (0.35, GLOW_PEAK * 0.55), (0.7, GLOW_PEAK * 0.16), (1.0, 0.0)):
                tone = QColor(red)
                tone.setAlphaF(alpha)
                gradient.setColorAt(stop, tone)
            painter = QPainter(image)
            painter.fillRect(image.rect(), gradient)
            dither(painter, image.rect())
            painter.end()
            picture = image.convertToFormat(QImage.Format.Format_RGB32)
            picture.setDevicePixelRatio(ratio)
            self.picture = picture
        return self.picture

    def paint(self, painter, region):
        if self.level <= 0.0 or not self.area(self.at).intersects(region):
            return
        from ..theme import blit
        picture = self.light(painter.device().devicePixelRatioF())
        painter.setOpacity(self.level)
        blit(painter, picture, self.at.x() - GLOW_RADIUS, self.at.y() - GLOW_RADIUS)
        painter.setOpacity(1.0)


def _ease_in():
    from PySide6.QtCore import QEasingCurve
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    curve.addCubicBezierSegment(QPointF(0.4, 0.0), QPointF(1.0, 1.0), QPointF(1.0, 1.0))
    return curve
