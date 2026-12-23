"""The sign-in screens (sign-in plan rev 47, round 1): Welcome, Sign in, Create account, Check your e-mail,
Setting up this PC, the ten-PC limit, Choose your username and Finish in your browser (Google), drawn from
SignInFlow.

The window keeps its top bar; the sidebar and search are away while these show. build13 (the owner: "centered,
simple black background, professional"): one column in the middle of a plain near-black page, with "Early test
· version · Need help?" at its foot. A step change fades the form only (70 ms out, 150 ms in, nothing slides). A wrong password shakes its field (260 ms, 6/4/2 px), then the error line
opens (200 ms). The setup rows tick in 160 ms and each shows at least 400 ms (SignInFlow times them)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QGuiApplication, QIcon, QKeySequence, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QShortcut)
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
                               QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from ..components import (ASSETS, COLORS, FadeCover, Spinner, _render_svg, backdrop_of, icon_pixmap,
                          reduces_motion, update_busy)
from ..signin_flow import (BROWSER, CHECK_EMAIL, CHECK_STOPPED, CODE_DIGITS, CREATE, DENIED, EXPIRED, MIN_PASSWORD,
                           RESET, RESET_SENT, SETTING_UP, SIGN_IN, TEN_PCS, USERNAME, WELCOME)
from .. import error_registry
from ..signin_errors import NBH
from ..theme import Tween, soft_ease
from ..painting import ends_painters

FORM_WIDTH = 384
WELCOME_TITLE = "Share your worlds!"                       # 21 Dec (the owner)
WELCOME_TEXT = "Your PCs, your friends, no rented servers."   # one line; "worlds" is in the headline already
PAGE_COLOUR = "#0A0909"   # plain near-black under the column (build13)
FRAME_COLOUR = "#0F0D0E"  # the card the forms sit on (21 Dec): a step lighter than the page, flat so a fade matches
FRAME_PAD = 32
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
GOOGLE = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">'
          '<path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12'
          'c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20'
          'c0-1.3-.1-2.4-.4-3.5z"/>'
          '<path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 '
          '24 4 16.3 4 9.7 8.3 6.3 14.7z"/>'
          '<path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8'
          'l-6.5 5C9.5 39.6 16.2 44 24 44z"/>'
          '<path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24'
          'c0-1.3-.1-2.4-.4-3.5z"/></svg>')
EYE = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{c}"><path d="M12 5C6.5 5 2.7 9.3 1.5 '
       '12c1.2 2.7 5 7 10.5 7s9.3-4.3 10.5-7C21.3 9.3 17.5 5 12 5zm0 11a4 4 0 1 1 0-8 4 4 0 0 1 0 8zm0-6a2 2 0 1 0 '
       '0 4 2 2 0 0 0 0-4z"/></svg>')
EYE_OFF = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{c}" stroke-width="2" '
           'stroke-linecap="round"><path d="M3 3l18 18"/><path d="M10.6 6.1A10 10 0 0 1 12 6c5.2 0 8.6 4 9.8 6-.5 '
           '.9-1.4 2.2-2.7 3.4M6.5 7.5C4.4 8.8 2.9 10.7 2.2 12c1.2 2 4.6 6 9.8 6 1.7 0 3.2-.4 4.5-1.1"/>'
           '<path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>')
WIFI_OFF = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{c}" stroke-width="2.2" '
            'stroke-linecap="round"><path d="M3 3l18 18"/><path d="M8.5 16.4a5 5 0 0 1 7 0"/><path d="M5 12.9a10 10 0 '
            '0 1 4.2-2.4M19 12.9a10 10 0 0 0-2.2-1.6"/><path d="M1.6 9.4a15 15 0 0 1 4.6-2.9M22.4 9.4A15 15 0 0 0 '
            '11 5.6"/><circle cx="12" cy="20" r="1" fill="{c}"/></svg>')
HOURGLASS = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{c}"><path d="M6 2h12v2h-1v3.2a5 5 '
             '0 0 1-2.2 4.1L13.3 12l1.5.7A5 5 0 0 1 17 16.8V20h1v2H6v-2h1v-3.2a5 5 0 0 1 2.2-4.1l1.5-.7-1.5-.7A5 5 0 '
             '0 1 7 7.2V4H6z"/></svg>')
CROSS = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="{c}"/>'
         '<path d="M8.5 8.5l7 7M15.5 8.5l-7 7" stroke="#2A0F12" stroke-width="2.2" stroke-linecap="round"/></svg>')
MAIL = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{c}"><path d="M3.5 5h17A1.5 1.5 0 0 '
        '1 22 6.5v11a1.5 1.5 0 0 1-1.5 1.5h-17A1.5 1.5 0 0 1 2 17.5v-11A1.5 1.5 0 0 1 3.5 5zm.9 2.2v.3l7.6 5.2 7.6-5.2'
        'v-.3z"/></svg>')
AT = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{c}" stroke-width="2.4" '
      'stroke-linecap="round"><circle cx="12" cy="12" r="3.6"/><path d="M15.6 12v1.4a2.6 2.6 0 0 0 5.2 0V12a8.8 8.8 '
      '0 1 0-3.6 7.1"/></svg>')
KEY = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{c}"><path d="M14.5 3a6.5 6.5 0 1 1-2.1 '
       '12.65L10 18.05V20H8v2H4.5A1.5 1.5 0 0 1 3 20.5v-2.38a1.5 1.5 0 0 1 .44-1.06l4.91-4.91A6.5 6.5 0 0 1 14.5 3zm1.5 '
       '3.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3z"/></svg>')
PCS = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{c}"><path d="M2 5.5A1.5 1.5 0 0 1 3.5 4h13'
       'A1.5 1.5 0 0 1 18 5.5V8h-4.5A2.5 2.5 0 0 0 11 10.5V16H3.5A1.5 1.5 0 0 1 2 14.5zM6 18h5v2H6z"/>'
       '<path d="M13.5 9.5h7A1.5 1.5 0 0 1 22 11v8a1.5 1.5 0 0 1-1.5 1.5h-7A1.5 1.5 0 0 1 12 19v-8a1.5 1.5 0 0 1 '
       '1.5-1.5zm2 9h3"/></svg>')

STYLE = f"""
QWidget#signin QLabel[role="signin-title"] {{ font-size: 34px; font-weight: 700; letter-spacing: -0.4px; }}
QWidget#signin QLabel[role="signin-sub"] {{ color: {COLORS['secondary']}; font-size: 16px; }}
QWidget#signin QLabel[role="signin-label"] {{ font-size: 14px; font-weight: 600; }}
QWidget#signin QLabel[role="signin-eyebrow"] {{ color: {COLORS['accentHighlight']}; font-size: 13px;
  font-weight: 700; letter-spacing: 2.5px; }}
QWidget#signin QLabel[role="signin-small"] {{ color: {COLORS['secondary']}; font-size: 13px; }}
QWidget#signin QLabel[role="signin-or"] {{ color: {COLORS['secondary']}; font-size: 13px; }}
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
  padding: 4px 6px; min-height: 0; font-size: 14px; text-align: left; }}
QWidget#signin QPushButton[kind="back-link"]:hover {{ color: {COLORS['text']}; }}
QWidget#signin QPushButton#copyCode {{ background: #1F1A1B; border: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: 8px; min-height: 34px; max-height: 34px; padding: 0 12px; font-size: 14px; }}
QWidget#signin QPushButton#pcRemove {{ background: transparent; border: 1px solid rgba(255, 255, 255, 0.16);
  border-radius: 8px; min-height: 30px; max-height: 30px; padding: 0 12px; font-size: 13px; }}
QWidget#signin QLineEdit[signin="true"] {{ min-height: 44px; max-height: 44px; border-radius: 10px;
  background: #161314; font-size: 15px; padding: 0 14px; }}
QWidget#signin QLineEdit[signin="true"]:focus {{ border: 1px solid #E5202E; }}
QWidget#signin QLineEdit[signin="true"][dotted="true"] {{ font-size: 18px; }}
QWidget#signin QLineEdit[signin="true"][invalid="true"] {{ border: 1px solid #E5202E; }}
QWidget#signin QLineEdit[codeBox="true"] {{ min-height: 56px; max-height: 56px; min-width: 52px; max-width: 52px;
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


def or_line():
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    row.addWidget(rule(), 1, Qt.AlignmentFlag.AlignVCenter)
    word = text("or", "signin-or", wrap=False)
    row.addWidget(word, 0, Qt.AlignmentFlag.AlignVCenter)
    row.addWidget(rule(), 1, Qt.AlignmentFlag.AlignVCenter)
    return holder


GOOGLE_GAP = 10   # between the G and "Continue with Google" (design review 1)


@ends_painters
def google_button(action):
    widget = big_button("Continue with Google", action, "secondary")
    from PySide6.QtGui import QIcon
    ratio = 2.0
    image = QPixmap(round((18 + GOOGLE_GAP) * ratio), round(18 * ratio))
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.drawPixmap(QPointF(0, 0), _render_svg(GOOGLE, 18))
    painter.end()
    widget.setIcon(QIcon(image))
    widget.setIconSize(QSize(18 + GOOGLE_GAP, 18))
    return widget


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


def fit(label, words, width):
    """Set ``words`` and keep room for every wrapped line (a stacked page doesn't pass height-for-width on)."""
    label.setText(words)
    label.setMinimumHeight(label.heightForWidth(width) if words else 0)


INNER = FORM_WIDTH - 16 * 2 - 16 - 10   # words beside a mark inside a 16 px padded box


def keep_code(words):
    """A code ("SV-AUTH-001", "K7QM-3XWP") never breaks at its dashes."""
    return words.replace("SV-AUTH-", f"SV{NBH}AUTH{NBH}")


def curly(words):
    """The registry's straight apostrophes as the screens print them."""
    return words.replace("'", "’")


# Pieces ------------------------------------------------------------------------------------------------
class StepMark(QWidget):
    """A setup row's mark: an empty ring, a turning arc (now), a green tick drawn in 160 ms, or a red cross."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(20, 20)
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
            painter.drawPixmap(0, 0, svg_pixmap(CROSS, "#F87171", 20))
            return
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 70), 1.6))
        painter.drawEllipse(box)
        if self.state == "now":
            pen = QPen(QColor(COLORS["accentHighlight"]), 2.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(box, -self.angle * 16, 100 * 16)


class SetupRows(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("signinCard")
        column = QVBoxLayout(self)
        column.setContentsMargins(18, 4, 18, 4)
        column.setSpacing(0)
        self.marks, self.words = [], []
        for index in range(3):
            if index:
                column.addWidget(rule())
            line = QWidget()
            line.setFixedHeight(51)
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(14)
            mark = StepMark()
            words = QLabel()
            words.setProperty("role", "signin-row")
            words.setTextFormat(Qt.TextFormat.RichText)
            row.addWidget(mark)
            row.addWidget(words, 1)
            column.addWidget(line)
            self.marks.append(mark)
            self.words.append(words)

    def show_state(self, device_name, ticked, failed, animate=True):
        from html import escape
        texts = ("Signed in", f"Linking <b>{escape(device_name)}</b> to your account", "Ready")
        names = ("Signed in", f"Linking {device_name} to your account", "Ready")
        for index, (mark, words) in enumerate(zip(self.marks, self.words)):
            if index < ticked:
                state = "done"
            elif index == ticked:
                state = "failed" if failed else "now"
            else:
                state = "pending"
            mark.set_state(state, animate)
            words.setText(texts[index])
            words.setAccessibleName(f"{names[index]}: {mark.accessibleName()}")
            pending = state == "pending"
            if words.property("pending") != pending:
                words.setProperty("pending", pending)
                words.style().unpolish(words)
                words.style().polish(words)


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


DOT_SIZE = 18   # the board's spaced password dots: 18 px, about .18 em apart (design review 3)


class PasswordField(QLineEdit):
    """A password field with an eye that shows the words; it hides them again when the screen is left."""

    EYE = 18   # the board's eye: 18 px, muted

    def __init__(self):
        super().__init__()
        self.setEchoMode(QLineEdit.EchoMode.Password)
        self.setProperty("signin", True)
        self.setAccessibleName("Password")
        self.eye = QToolButton(self)
        self.eye.setObjectName("passwordEye")
        self.eye.setCursor(Qt.CursorShape.PointingHandCursor)
        self.eye.setIconSize(QSize(self.EYE, self.EYE))
        self.eye.setFixedSize(self.EYE + 12, self.EYE + 12)
        self.eye.setStyleSheet("QToolButton { border: 0; background: transparent; padding: 0; }")
        self.eye.clicked.connect(self.toggle)
        self.setTextMargins(0, 0, self.EYE + 12, 0)
        self.textChanged.connect(lambda _text: self._dots())
        self._paint_eye()
        FocusRing(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.eye.move(self.width() - self.eye.width() - 8, (self.height() - self.eye.height()) // 2)

    def _paint_eye(self):
        from PySide6.QtGui import QIcon
        shown = self.echoMode() == QLineEdit.EchoMode.Normal
        self.eye.setIcon(QIcon(svg_pixmap(EYE_OFF if shown else EYE, COLORS["secondary"], self.EYE)))
        self.eye.setToolTip("Hide password" if shown else "Show password")
        self.eye.setAccessibleName(self.eye.toolTip())
        self._dots()

    def _dots(self):
        """Hidden words show as 18 px dots with room between them; shown words and the placeholder keep the
        field's own font."""
        dotted = self.echoMode() == QLineEdit.EchoMode.Password and bool(self.text())
        if bool(self.property("dotted")) == dotted:
            return
        self.setProperty("dotted", dotted)   # the style sheet's size: 18 px dots, 15 px words
        font = QFont(self.font())
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, round(DOT_SIZE * 0.18, 1) if dotted else 0)
        self.setFont(font)
        self.style().unpolish(self)
        self.style().polish(self)

    def toggle(self):
        self.setEchoMode(QLineEdit.EchoMode.Normal if self.echoMode() == QLineEdit.EchoMode.Password
                         else QLineEdit.EchoMode.Password)
        self._paint_eye()

    def conceal(self):
        if self.echoMode() != QLineEdit.EchoMode.Password:
            self.setEchoMode(QLineEdit.EchoMode.Password)
            self._paint_eye()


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


def caps_lock_on():
    """Caps Lock's state on Windows (GetKeyState); False where it can't be read."""
    import sys
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetKeyState(0x14) & 1)
    except (AttributeError, OSError):
        return False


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
    """One digit of the six-box code field: digits only; Backspace goes back; a paste fills them all."""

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
    """Six boxes (round 2's code from the e-mail). The sixth digit sends it (``complete``); a wrong code
    shakes the row and empties it."""

    complete = Signal(str)

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.boxes = [CodeBox(self, index) for index in range(CODE_DIGITS)]
        for box in self.boxes:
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
class SignInScreen(QWidget):
    """Everything under the top bar while Connect has no key for this PC."""

    help_requested = Signal()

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
        self.back = link("Back", self.flow.back, "back-link", "Back")
        self.back.setIcon(QIcon(_render_svg(CHEVRON_LEFT, 14)))   # the board: a 14 px chevron, muted (review 7)
        self.back.setIconSize(QSize(14 + 6, 14))
        top.addWidget(self.back)
        top.addStretch(1)
        left.addLayout(top)
        left.addStretch(1)
        self.forms = FitStack()
        self.forms.setFixedWidth(FORM_WIDTH)
        # 21 Dec (the owner): the forms sit on a card, centred, the cursor's glow behind it (CursorGlow).
        self.frame = CardFrame()
        self.frame.setObjectName("signinFrame")
        self.frame.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)
        framed = QVBoxLayout(self.frame)
        framed.setContentsMargins(FRAME_PAD, FRAME_PAD, FRAME_PAD, FRAME_PAD)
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
        outer.addWidget(self.left, 1)

        self.pages = {}
        self.build_welcome()
        self.build_sign_in()
        self.build_create()
        self.build_check_email()
        self.build_check_stopped()
        self.build_setup()
        self.build_ten_pcs()
        self.build_username()
        self.build_reset()
        self.build_browser()
        self.build_outcome()
        for name, page in self.pages.items():
            page.setObjectName(f"page-{name}")
            column = page.layout()
            column.insertStretch(0, 1)   # each form sits in the middle of the column, whatever its height
            column.addStretch(1)
            self.forms.addWidget(page)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.flow.back,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.tick = QTimer(self)
        self.tick.setInterval(1000)
        self.tick.timeout.connect(self.refresh_clocks)
        self.glow = CursorGlow(self)
        self.stagger = []
        self.staggered = False
        self.refresh(animate=False)

    # Building ---------------------------------------------------------------------------------------
    def page(self, name, spacing=0):
        widget = QWidget()
        column = QVBoxLayout(widget)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(spacing)
        self.pages[name] = widget
        return widget, column

    def build_welcome(self):
        page, column = self.page("welcome")
        centre = Qt.AlignmentFlag.AlignHCenter
        logo = QLabel()
        logo.setFixedSize(64, 64)
        logo.setPixmap(_render_svg((ASSETS / "sharever-icon.svg").read_text(encoding="utf-8"), 64))
        logo.setAccessibleName("Sharever")
        column.addWidget(logo, 0, centre)
        column.addSpacing(28)
        title = text(WELCOME_TITLE, "signin-title")
        title.setAlignment(centre)
        title.setAccessibleName(WELCOME_TITLE)
        column.addWidget(title)
        column.addSpacing(12)
        sub = text(WELCOME_TEXT.replace(". No", ".\nNo"), "signin-sub", name=WELCOME_TEXT)   # two even lines
        sub.setAlignment(centre)
        column.addWidget(sub)
        column.addSpacing(32)
        self.welcome_buttons = QWidget()
        buttons = QVBoxLayout(self.welcome_buttons)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(10)
        self.create = big_button("Create account", self.flow.create_account)
        self.open_sign_in = big_button("Sign in", self.flow.open_sign_in, "secondary")
        buttons.addWidget(self.create)
        buttons.addWidget(self.open_sign_in)
        self.welcome_google_part = QWidget()
        google = QVBoxLayout(self.welcome_google_part)
        google.setContentsMargins(0, 8, 0, 0)
        google.setSpacing(16)
        google.addWidget(or_line())
        self.welcome_google = google_button(self.flow.google_route)
        google.addWidget(self.welcome_google)
        buttons.addWidget(self.welcome_google_part)
        column.addWidget(self.welcome_buttons)

        self.offline = QWidget()
        offline = QVBoxLayout(self.offline)
        offline.setContentsMargins(0, 0, 0, 0)
        offline.setSpacing(18)
        card = QFrame()
        card.setObjectName("signinCard")
        inner = QHBoxLayout(card)
        inner.setContentsMargins(16, 16, 16, 18)
        inner.setSpacing(14)
        inner.addWidget(tile(WIFI_OFF, 44, 22), 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(4)
        reach = error_registry.entry("SV-AUTH-030")
        words.addWidget(text("Can’t reach Sharever right now", "signin-card-title"))
        words.addWidget(text(keep_code(f"Check your internet. Connect tries again every 10 seconds. ({reach.code})"),
                             "signin-small"))
        inner.addLayout(words, 1)
        offline.addWidget(card)
        self.offline_retry = big_button("Try again", self.flow.check, "secondary")
        offline.addWidget(self.offline_retry)
        line = QHBoxLayout()
        line.setSpacing(8)
        self.offline_spinner = Spinner(self.offline)
        line.addWidget(self.offline_spinner)
        self.offline_line = text("", "signin-small", wrap=False)
        tabular(self.offline_line)
        line.addWidget(self.offline_line, 1)
        offline.addLayout(line)
        column.addWidget(self.offline)

    def build_sign_in(self):
        page, column = self.page("sign_in")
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
        self.banner_gap.setFixedHeight(26)
        column.addWidget(self.banner_gap)
        column.addWidget(text("Welcome back", "signin-title"))
        column.addSpacing(10)
        column.addWidget(text("Sign in once and this PC remembers you.", "signin-sub"))
        column.addSpacing(22)
        column.addWidget(text("E-mail", "signin-label", wrap=False))
        column.addSpacing(8)
        self.email = field("E-mail", email=True)
        self.email.returnPressed.connect(self.submit)
        column.addWidget(self.email)
        column.addSpacing(18)
        labels = QHBoxLayout()
        labels.addWidget(text("Password", "signin-label", wrap=False))
        labels.addStretch(1)
        self.forgot = link("Forgot password?", self.flow.forgot_password)
        labels.addWidget(self.forgot)
        column.addLayout(labels)
        column.addSpacing(8)
        self.password = PasswordField()
        self.password.returnPressed.connect(self.submit)
        column.addWidget(self.password)
        self.form_error = ErrorLine()
        column.addWidget(self.form_error)
        column.addSpacing(20)
        self.sign_in_button = big_button("Sign in", self.submit)
        column.addWidget(self.sign_in_button)
        column.addSpacing(18)
        column.addWidget(or_line())
        column.addSpacing(18)
        self.google = google_button(self.flow.google_route)
        column.addWidget(self.google)
        column.addSpacing(18)
        new = QHBoxLayout()
        new.setSpacing(4)
        new.addWidget(text("New here?", "signin-small", wrap=False))
        self.create_link = link("Create account", self.flow.create_account)
        new.addWidget(self.create_link)
        new.addStretch(1)
        column.addLayout(new)
        self.shake_password = Shake(self.password, then=lambda: self.form_error.show_error(self.flow.error))
        self.shake_email = Shake(self.email, then=lambda: self.form_error.show_error(self.flow.error))
        page.setTabOrder(self.email, self.password)   # Tab: field to field only (mouse first, the owner)

    def build_create(self):
        page, column = self.page("create")
        column.addWidget(text("Create your account", "signin-title"))
        column.addSpacing(10)
        column.addWidget(text("One minute, then you’re ready to play.", "signin-sub"))
        column.addSpacing(20)
        self.create_google_part = QWidget()
        google = QVBoxLayout(self.create_google_part)
        google.setContentsMargins(0, 0, 0, 18)
        google.setSpacing(16)
        self.create_google = google_button(self.flow.google_route)
        google.addWidget(self.create_google)
        holder = QWidget()
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        line.addWidget(rule(), 1, Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(text("or with your e-mail", "signin-or", wrap=False), 0, Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(rule(), 1, Qt.AlignmentFlag.AlignVCenter)
        google.addWidget(holder)
        column.addWidget(self.create_google_part)

        def block(label, widget, helper=""):
            column.addWidget(text(label, "signin-label", wrap=False))
            column.addSpacing(8)
            column.addWidget(widget)
            words = text(helper, "signin-small") if helper else None
            if words is not None:
                words.setContentsMargins(0, 6, 0, 0)
                column.addWidget(words)
            error = ErrorLine()
            column.addWidget(error)
            return words, error

        self.c_name = field("Display name")
        self.c_name.setMaxLength(60)
        self.c_name_help, self.c_name_error = block("Display name", self.c_name,
                                                    "What your friends see. You can change it later.")
        column.addSpacing(16)
        self.c_email = field("E-mail", email=True)
        _, self.c_email_error = block("E-mail", self.c_email)
        # The address has an account already: the ways in, right under the words (Google is the button above).
        self.c_taken = QWidget()
        taken = QHBoxLayout(self.c_taken)
        taken.setContentsMargins(22, 6, 0, 0)   # in line with the words beside the warning mark
        taken.setSpacing(18)
        self.c_taken_sign_in = link("Sign in instead", self.flow.open_sign_in)
        self.c_taken_forgot = link("Forgot password?", self.flow.forgot_password)
        taken.addWidget(self.c_taken_sign_in)
        taken.addWidget(self.c_taken_forgot)
        taken.addStretch(1)
        self.c_taken.hide()
        column.addWidget(self.c_taken)
        column.addSpacing(16)
        self.c_password = PasswordField()
        self.c_password_help, self.c_password_error = block("Password", self.c_password,
                                                            f"At least {MIN_PASSWORD} characters.")
        self.caps = text("Caps Lock is on.", "signin-small")
        self.caps.setContentsMargins(0, 4, 0, 0)
        self.caps.hide()
        column.addWidget(self.caps)
        self.create_error = ErrorLine()   # an answer from the service that isn't about one field
        column.addWidget(self.create_error)
        column.addSpacing(20)
        self.create_button = big_button("Create account", self.submit_create)
        column.addWidget(self.create_button)
        column.addSpacing(16)
        # The board (design review 8): two lines, the links white semibold without underline, and "Already have
        # an account? Sign in" in the same paragraph.
        legal = QLabel(f'By creating an account you agree to the {inline_link("terms", "Terms")} and the '
                       f'{inline_link("privacy", "Privacy Policy")}. '
                       f'Already have an account? {inline_link("signin", "Sign in")}')
        legal.setProperty("role", "signin-legal")
        legal.setWordWrap(True)
        legal.setTextFormat(Qt.TextFormat.RichText)
        legal.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
        legal.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        legal.setAccessibleName("By creating an account you agree to the Terms and the Privacy Policy. "
                                "Already have an account? Sign in")
        legal.linkActivated.connect(lambda which: {"terms": self.flow.open_terms, "privacy": self.flow.open_privacy,
                                                   "signin": self.flow.open_sign_in}[which]())
        self.legal = legal
        column.addWidget(legal)
        for widget, name in ((self.c_name, "name"), (self.c_email, "email"), (self.c_password, "password")):
            widget.returnPressed.connect(self.submit_create)
            widget.editingFinished.connect(lambda name=name: self.left_field(name))
            widget.textEdited.connect(lambda _=None, name=name: self.edited_field(name))
        self.c_password.installEventFilter(self)
        page.setTabOrder(self.c_name, self.c_email)   # Tab: field to field only (mouse first, the owner)
        page.setTabOrder(self.c_email, self.c_password)

    def build_check_email(self):
        page, column = self.page("check_email")
        column.addWidget(tile(MAIL))
        column.addSpacing(24)
        column.addWidget(text("Check your e-mail", "signin-title"))
        column.addSpacing(10)
        self.check_words = QLabel()
        self.check_words.setProperty("role", "signin-sub")
        self.check_words.setWordWrap(True)
        self.check_words.setTextFormat(Qt.TextFormat.RichText)
        column.addWidget(self.check_words)
        column.addSpacing(18)
        # Round 1: the link
        self.link_part = QWidget()
        link_part = QVBoxLayout(self.link_part)
        link_part.setContentsMargins(0, 0, 0, 0)
        link_part.setSpacing(0)
        waiting = QHBoxLayout()
        waiting.setSpacing(10)
        spinner = Spinner(self.link_part)
        spinner.setFixedSize(16, 16)   # the board's 16 px (design review 9)
        waiting.addWidget(spinner)
        waiting.addWidget(text("Waiting for you to open the link…", "signin-row", wrap=False), 1)
        link_part.addLayout(waiting)
        link_part.addSpacing(18)
        self.opened_link = big_button("Link opened", self.flow.check_link)
        link_part.addWidget(self.opened_link)
        column.addWidget(self.link_part)
        # Round 2: the code
        self.code_part = QWidget()
        code_part = QVBoxLayout(self.code_part)
        code_part.setContentsMargins(0, 0, 0, 0)
        code_part.setSpacing(0)
        self.code_boxes = CodeBoxes()
        self.code_boxes.complete.connect(self.flow.submit_code)
        code_part.addWidget(self.code_boxes)
        self.code_error = ErrorLine()
        code_part.addWidget(self.code_error)
        column.addWidget(self.code_part)
        self.check_note = ErrorLine()
        column.addWidget(self.check_note)
        self.check_line = text("", "signin-small")
        self.check_line.setContentsMargins(0, 10, 0, 0)
        column.addWidget(self.check_line)
        column.addSpacing(14)
        row = QHBoxLayout()
        self.resend_link = link("Send it again", self.flow.resend)
        tabular(self.resend_link)
        row.addWidget(self.resend_link)
        row.addStretch(1)
        self.another_email = link("Use another e-mail", self.flow.use_another_email)
        row.addWidget(self.another_email)
        column.addLayout(row)
        column.addSpacing(16)
        # "Sign in instead" ends the sentence, white semibold (design review 9).
        foot = QLabel("Nothing arrived? Check your spam folder. Already have an account with this e-mail? "
                      + inline_link("signin", "Sign in instead"))
        foot.setProperty("role", "signin-small")
        foot.setWordWrap(True)
        foot.setTextFormat(Qt.TextFormat.RichText)
        foot.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
        foot.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        foot.setAccessibleName("Nothing arrived? Check your spam folder. Already have an account with this e-mail? "
                               "Sign in instead")
        foot.linkActivated.connect(lambda _which: self.flow.open_sign_in())
        self.check_sign_in = foot
        column.addWidget(foot)

    def build_check_stopped(self):
        page, column = self.page("check_stopped")
        column.addWidget(tile(HOURGLASS))
        column.addSpacing(24)
        column.addWidget(text("Check your e-mail", "signin-title"))
        column.addSpacing(10)
        column.addWidget(text("Connect stopped waiting after 15 minutes. When you’ve opened the link in the e-mail, "
                              "sign in.", "signin-sub"))
        column.addSpacing(20)
        self.stopped_sign_in = big_button("Sign in", self.flow.open_sign_in)
        column.addWidget(self.stopped_sign_in)
        column.addSpacing(16)
        row = QHBoxLayout()
        row.addWidget(text("Link gone or expired?", "signin-small", wrap=False))
        row.addStretch(1)
        self.new_link = link("Send a new link", self.flow.resend)
        row.addWidget(self.new_link)
        column.addLayout(row)
        self.stopped_line = text("", "signin-small")
        self.stopped_line.setContentsMargins(0, 10, 0, 0)
        column.addWidget(self.stopped_line)
        self.stopped_error = ErrorLine()
        column.addWidget(self.stopped_error)

    def build_username(self):
        page, column = self.page("username")
        column.addWidget(tile(AT))
        column.addSpacing(24)
        column.addWidget(text("Pick a username", "signin-title"))
        column.addSpacing(10)
        column.addWidget(text("Friends find you by this name. You can change it later.", "signin-sub"))
        column.addSpacing(22)
        column.addWidget(text("Username", "signin-label", wrap=False))
        column.addSpacing(8)
        self.username = field("Username")
        self.username.setMaxLength(20)
        self.username.setInputMethodHints(Qt.InputMethodHint.ImhPreferLowercase
                                          | Qt.InputMethodHint.ImhNoAutoUppercase)
        self.username.textEdited.connect(self.username_edited)
        self.username.returnPressed.connect(self.submit_username)
        column.addWidget(self.username)
        self.username_help = text("3 to 20 characters: lowercase letters, numbers and _", "signin-small")
        self.username_help.setContentsMargins(0, 6, 0, 0)
        column.addWidget(self.username_help)
        self.username_error = ErrorLine()
        column.addWidget(self.username_error)
        column.addSpacing(20)
        self.username_button = big_button("Continue", self.submit_username)
        column.addWidget(self.username_button)

    def build_reset(self):
        """B1: the e-mail for the reset link. B2: the same answer whether or not the address has an account."""
        page, column = self.page("reset")
        column.addWidget(tile(KEY))
        column.addSpacing(24)
        column.addWidget(text("Reset your password", "signin-title"))
        column.addSpacing(10)
        column.addWidget(text("Type the e-mail of your account. A reset link goes there.", "signin-sub"))
        column.addSpacing(22)
        column.addWidget(text("E-mail", "signin-label", wrap=False))
        column.addSpacing(8)
        self.r_email = field("E-mail")
        self.r_email.setInputMethodHints(Qt.InputMethodHint.ImhEmailCharactersOnly)
        self.r_email.textEdited.connect(self.reset_edited)
        column.addWidget(self.r_email)
        self.reset_error = ErrorLine()
        column.addWidget(self.reset_error)
        column.addSpacing(20)
        self.reset_button = big_button("Send reset link", self.submit_reset)
        column.addWidget(self.reset_button)
        column.addSpacing(18)
        self.reset_back = link("Back to sign in", self.flow.open_sign_in)
        column.addWidget(self.reset_back)

        page, column = self.page("reset_sent")
        column.addWidget(tile(MAIL))
        column.addSpacing(24)
        column.addWidget(text("Check your e-mail", "signin-title"))
        column.addSpacing(10)
        column.addWidget(text("If that e-mail has an account, a reset link is on its way.", "signin-sub"))
        column.addSpacing(18)
        note = QFrame()
        note.setObjectName("signinCard")
        inner = QHBoxLayout(note)
        inner.setContentsMargins(16, 14, 16, 14)
        inner.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(icon_pixmap("Info", "secondary", 15))
        mark.setFixedSize(16, 18)
        inner.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        words = text("Open the link, choose a new password there, then come back and sign in.", "signin-small")
        words.setStyleSheet(f"color: {COLORS['text']};")
        inner.addWidget(words, 1)
        column.addWidget(note)
        column.addSpacing(18)
        self.reset_sent_back = big_button("Back to sign in", self.flow.open_sign_in)
        column.addWidget(self.reset_sent_back)
        column.addSpacing(16)
        row = QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(text("Nothing arrived? Check your spam folder.", "signin-small"), 1)
        self.reset_resend = link("Send it again", self.flow.resend_reset)
        tabular(self.reset_resend)
        row.addWidget(self.reset_resend, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(row)
        self.reset_line = text("", "signin-small")
        self.reset_line.setContentsMargins(0, 10, 0, 0)
        column.addWidget(self.reset_line)
        self.reset_sent_error = ErrorLine()
        column.addWidget(self.reset_sent_error)

    def build_setup(self):
        page, column = self.page("setting_up")
        self.setup_title = text("Setting up this PC…", "signin-title")
        column.addWidget(self.setup_title)
        column.addSpacing(10)
        self.setup_sub = text("A few seconds. Nothing to do here.", "signin-sub")
        column.addWidget(self.setup_sub)
        column.addSpacing(22)
        self.rows = SetupRows()
        column.addWidget(self.rows)
        self.slow = QWidget()
        slow = QHBoxLayout(self.slow)
        slow.setContentsMargins(0, 18, 0, 0)
        slow.setSpacing(16)
        slow.addWidget(text("This is taking longer than usual. Connect keeps trying.", "signin-small"), 1)
        self.slow_cancel = link("Cancel", self.flow.cancel_setup)
        slow.addWidget(self.slow_cancel, 0, Qt.AlignmentFlag.AlignTop)
        column.addWidget(self.slow)
        self.setup_failed = QWidget()
        failed = QVBoxLayout(self.setup_failed)
        failed.setContentsMargins(0, 18, 0, 0)
        failed.setSpacing(18)
        box = QFrame()
        box.setObjectName("signinError")
        inner = QHBoxLayout(box)
        inner.setContentsMargins(16, 14, 16, 14)
        inner.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(icon_pixmap("Alert", "#F87171", 15))
        mark.setFixedSize(16, 18)
        inner.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        self.setup_error = text("", "signin-small")
        self.setup_error.setStyleSheet(f"color: {COLORS['text']};")
        inner.addWidget(self.setup_error, 1)
        failed.addWidget(box)
        self.setup_retry = big_button("Try again", self.flow.retry_setup)
        failed.addWidget(self.setup_retry)
        foot = QHBoxLayout()
        foot.addWidget(text("No need to type your password again.", "signin-small"), 1)
        self.report = link("Report a problem", lambda: self.help_requested.emit())
        foot.addWidget(self.report, 0, Qt.AlignmentFlag.AlignTop)
        failed.addLayout(foot)
        column.addWidget(self.setup_failed)

    def build_ten_pcs(self):
        page, column = self.page("ten_pcs")
        column.addWidget(tile(PCS))
        column.addSpacing(24)
        column.addWidget(text(error_registry.entry("SV-AUTH-021").title.rstrip("."), "signin-title"))
        column.addSpacing(10)
        self.pcs_words = text("", "signin-sub")
        column.addWidget(self.pcs_words)
        column.addSpacing(20)
        self.pcs_open = big_button("Open Your PCs on sharever.app", self.flow.open_pcs_page, "secondary")
        column.addWidget(self.pcs_open)
        column.addSpacing(10)
        self.pcs_retry = big_button("Try again", self.flow.retry_setup)
        column.addWidget(self.pcs_retry)
        column.addSpacing(16)
        foot = QHBoxLayout()
        foot.addWidget(text("A removed PC is signed out the next time it’s online.", "signin-small"), 1)
        self.pcs_cancel = link("Cancel", self.flow.cancel_setup)
        foot.addWidget(self.pcs_cancel, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(foot)

    def build_browser(self):
        page, column = self.page("browser")
        column.addWidget(text("Finish in your browser", "signin-title"))
        column.addSpacing(10)
        column.addWidget(text("Three quick steps on the page that just opened, then Connect carries on.",
                              "signin-sub"))
        column.addSpacing(20)

        def step(number, words):
            line = QHBoxLayout()
            line.setSpacing(14)
            badge = QLabel(str(number))
            badge.setObjectName("signinStep")
            badge.setFixedSize(26, 26)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setAccessibleName(f"Step {number}")
            line.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
            label = text(words, "signin-row")
            line.addWidget(label, 1)
            return line

        column.addLayout(step(1, "Sign in with Google on the page that just opened."))
        column.addSpacing(14)
        column.addLayout(step(2, "Type this code there:"))
        column.addSpacing(10)
        code_box = QFrame()
        code_box.setObjectName("signinCard")
        code = QHBoxLayout(code_box)
        code.setContentsMargins(18, 8, 8, 8)
        self.code = QLabel("")
        self.code.setProperty("role", "signin-code")
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        mono = QFont(self.code.font())
        mono.setFamilies(["Geist Mono", "Consolas"])
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.code.setFont(mono)
        code.addWidget(self.code, 1)
        self.copy = QPushButton("Copy")
        self.copy.setObjectName("copyCode")
        self.copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy.setIcon(QPixmap(icon_pixmap("Copy", "text", 14)))
        self.copy.setAutoDefault(False)
        self.copy.clicked.connect(self.copy_code)
        code.addWidget(self.copy)
        indent = QHBoxLayout()
        indent.setContentsMargins(40, 0, 0, 0)
        indent.addWidget(code_box)
        column.addLayout(indent)
        column.addSpacing(14)
        column.addLayout(step(3, "Press Approve."))
        column.addSpacing(16)
        waiting = QHBoxLayout()
        waiting.setSpacing(10)
        waiting.addWidget(Spinner(page))
        self.waiting = text("Waiting for your approval…", "signin-row", wrap=False)
        waiting.addWidget(self.waiting, 1)
        self.left_time = text("", "signin-row", wrap=False)
        self.left_time.setStyleSheet(f"color: {COLORS['secondary']};")
        tabular(self.left_time)
        waiting.addWidget(self.left_time)
        column.addLayout(waiting)
        self.browser_failed = text(keep_code(error_registry.show("SV-AUTH-025").line()), "signin-error")
        column.addWidget(self.browser_failed)
        column.addSpacing(16)
        self.open_again = big_button("Open the page again", self.flow.open_page_again, "secondary")
        column.addWidget(self.open_again)
        self.copy_address = big_button("Copy address", self.copy_url, "secondary")
        column.addWidget(self.copy_address)
        column.addSpacing(16)
        foot = QHBoxLayout()
        foot.addWidget(text("Connect never sees your Google password.", "signin-small"), 1)
        self.browser_cancel = link("Cancel", self.flow.cancel_browser)
        foot.addWidget(self.browser_cancel, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(foot)

    def build_outcome(self):
        page, column = self.page("outcome")
        self.outcome_tile = tile(HOURGLASS)
        column.addWidget(self.outcome_tile)
        column.addSpacing(24)
        self.outcome_title = text("", "signin-title")
        column.addWidget(self.outcome_title)
        column.addSpacing(10)
        self.outcome_words = text("", "signin-sub")
        column.addWidget(self.outcome_words)
        column.addSpacing(24)
        self.outcome_button = big_button("Try again", self.flow.google_route)
        column.addWidget(self.outcome_button)
        column.addSpacing(18)
        self.outcome_back = link("Back to sign in", lambda: self.flow.go(SIGN_IN))
        column.addWidget(self.outcome_back)

    # Showing ----------------------------------------------------------------------------------------
    PAGE_OF = {WELCOME: "welcome", SIGN_IN: "sign_in", SETTING_UP: "setting_up", TEN_PCS: "ten_pcs",
               BROWSER: "browser", EXPIRED: "outcome", DENIED: "outcome", CREATE: "create",
               CHECK_EMAIL: "check_email", CHECK_STOPPED: "check_stopped", USERNAME: "username",
               RESET: "reset", RESET_SENT: "reset_sent"}

    def refresh(self, animate=True):
        flow = self.flow
        name = self.PAGE_OF[flow.screen]
        self.fill(animate)
        if name != self.page_name:
            leaving = self.page_name
            self.page_name = name
            if leaving == "sign_in":
                self.password.clear()
                self.password.conceal()
            if leaving == "create":
                self.c_password.clear()
                self.c_password.conceal()
            if name == "check_email":
                self.code_boxes.clear()
            if name == "reset" and not self.r_email.text():
                self.r_email.setText(flow.email or self.email.text().strip())
            if name == "username" and not self.username.text():
                self.username.setText(flow.suggested)
            self.switch(self.pages[name], animate and leaving is not None)
        self.back.setVisible(flow.screen in (SIGN_IN, CREATE, CHECK_EMAIL, CHECK_STOPPED, RESET, RESET_SENT))
        running = flow.screen in (BROWSER,) or flow.wait_until is not None or flow.reachable is False
        if running and not self.tick.isActive():
            self.tick.start()
        elif not running:
            self.tick.stop()

    def fill(self, animate):
        flow = self.flow
        # Welcome
        offline = flow.reachable is False
        self.welcome_buttons.setVisible(not offline)
        self.offline.setVisible(offline)
        self.welcome_google_part.setVisible(flow.google)
        # Sign in
        self.banner.setVisible(bool(flow.banner))
        self.banner_gap.setVisible(bool(flow.banner))
        fit(self.banner_words, flow.banner or "", INNER)
        if flow.email and not self.email.text():
            self.email.setText(flow.email)
        self.google.setVisible(flow.google)
        waiting = flow.waiting()
        words = ("Signing in…" if flow.busy else f"Try again in {clock_text(waiting)}" if waiting else "Sign in")
        if self.sign_in_button.text() != words:
            self.sign_in_button.setText(words)
            update_busy(self.sign_in_button)
        self.sign_in_button.setEnabled(not flow.busy and not waiting)
        self.email.setReadOnly(flow.busy)
        self.password.setReadOnly(flow.busy)
        self.show_form_error(flow.error, animate)
        # Create account
        self.create_google_part.setVisible(flow.google)
        if flow.display_name and not self.c_name.text():
            self.c_name.setText(flow.display_name)
        if flow.email and not self.c_email.text():
            self.c_email.setText(flow.email)
        creating = flow.busy and flow.screen == CREATE
        words = "Creating your account…" if creating else "Create account"
        if self.create_button.text() != words:
            self.create_button.setText(words)
            update_busy(self.create_button)
        self.create_button.setEnabled(not creating)
        for widget in (self.c_name, self.c_email, self.c_password):
            widget.setReadOnly(creating)
        self.show_create_error(flow.create_error, animate)
        # Check your e-mail
        from html import escape
        if flow.code_entry:
            self.check_words.setText(f"A {CODE_DIGITS}-digit code is on its way to "
                                     f"<span style='color:{COLORS['text']}'>{escape(flow.email)}</span>.")
        else:
            self.check_words.setText(f"A link is on its way to <span style='color:{COLORS['text']}'>"
                                     f"{escape(flow.email)}</span>. Open it on any device and Connect carries on "
                                     "by itself.")
        self.check_words.setAccessibleName(self.check_words.text().replace(
            f"<span style='color:{COLORS['text']}'>", "").replace("</span>", ""))
        self.link_part.setVisible(not flow.code_entry)
        self.code_part.setVisible(flow.code_entry)
        self.opened_link.setEnabled(not flow.confirming)
        self.code_boxes.set_enabled(not flow.busy)
        previous_code = getattr(self, "_shown_code_error", None)
        self._shown_code_error = flow.code_error
        if flow.code_error is None:
            self.code_error.show_error(None)
        elif flow.code_error is not previous_code:
            if flow.code_error.code == "SV-AUTH-013" and animate and self.isVisible():
                self.code_boxes.wrong()
            else:
                self.code_boxes.clear()
            self.code_error.show_error(flow.code_error, animate)
        self.check_note.show_error(flow.check_note, animate)
        fit(self.check_line, flow.check_line, FORM_WIDTH)
        self.check_line.setVisible(bool(flow.check_line))
        self.resend_link.setText(("Send a new code" if flow.code_entry else "Send it again")
                                 + (f" in {clock_text(flow.seconds_to_resend())}" if flow.seconds_to_resend() else ""))
        self.resend_link.setEnabled(not flow.seconds_to_resend())
        self.resend_link.setAccessibleName(self.resend_link.text())
        # Check stopped (A2)
        fit(self.stopped_line, flow.check_line if flow.screen == CHECK_STOPPED else "", FORM_WIDTH)
        self.stopped_error.show_error(flow.check_note if flow.screen == CHECK_STOPPED else None, animate)
        # Reset your password (B1, B2)
        sending = flow.busy and flow.screen == RESET
        words = "Sending…" if sending else "Send reset link"
        if self.reset_button.text() != words:
            self.reset_button.setText(words)
            update_busy(self.reset_button)
        self.reset_button.setEnabled(not sending)
        self.r_email.setReadOnly(sending)
        on_form = flow.screen == RESET
        mark_invalid(self.r_email, on_form and flow.reset_error is not None and flow.reset_error.field == "email")
        self.reset_error.show_error(flow.reset_error if on_form else None, animate)
        self.reset_sent_error.show_error(flow.reset_error if flow.screen == RESET_SENT else None, animate)
        wait = flow.seconds_to_resend() if flow.screen == RESET_SENT else 0
        self.reset_resend.setText("Send it again" + (f" in {clock_text(wait)}" if wait else ""))
        self.reset_resend.setEnabled(not wait and not flow.busy)
        self.reset_resend.setAccessibleName(self.reset_resend.text())
        fit(self.reset_line, flow.reset_line, FORM_WIDTH)
        self.reset_line.setVisible(bool(flow.reset_line))
        # Choose your username
        busy = flow.username_busy
        words = "Saving…" if busy else "Continue"
        if self.username_button.text() != words:
            self.username_button.setText(words)
            update_busy(self.username_button)
        self.username_button.setEnabled(not busy and flow.username_error is None)
        self.username.setReadOnly(busy)
        mark_invalid(self.username, flow.username_error is not None)
        self.username_help.setVisible(flow.username_error is None)
        previous_name = getattr(self, "_shown_username_error", None)
        self._shown_username_error = flow.username_error
        if flow.username_error is not previous_name:
            self.username_error.show_error(flow.username_error, animate)
            if flow.username_error is not None and self.page_name == "username":
                self.username.setFocus(Qt.FocusReason.OtherFocusReason)
        # Setting up
        failed = flow.setup_error is not None
        self.setup_title.setText("Setting up this PC" if failed else "Setting up this PC…")
        self.setup_sub.setText("One step didn’t work. Your sign-in is fine." if failed
                               else "A few seconds. Nothing to do here.")
        self.rows.show_state(self.device_name, flow.rows, failed, animate)
        self.slow.setVisible(flow.slow and not failed and flow.rows < 3)
        self.setup_failed.setVisible(failed)
        if failed:
            fit(self.setup_error, keep_code(flow.setup_error.line()), INNER)
        # Ten PCs
        if flow.pcs_error is not None:
            body = error_registry.entry("SV-AUTH-021").body
            self.pcs_words.setText(keep_code(f"{body} ({flow.pcs_error.code})"))
        # Browser
        self.code.setText(flow.code or "")
        self.code.setAccessibleName(f"Code {' '.join(flow.code or '')}")
        self.browser_failed.setVisible(flow.open_failed)
        self.copy_address.setVisible(flow.open_failed)
        self.open_again.setVisible(not flow.open_failed)
        left = flow.seconds_left()
        self.left_time.setText(clock_text(left) if left is not None else "")
        # Expired or denied
        if flow.screen == EXPIRED:
            self.outcome_tile.setPixmap(svg_pixmap(HOURGLASS, "#FF5A5F", 24))
            self.outcome_title.setText("The code expired")
            self.outcome_words.setText(keep_code(flow.browser_error.line()))
            self.outcome_button.setText("Get a new code")
        elif flow.screen == DENIED:
            self.outcome_tile.setPixmap(svg_pixmap(CROSS, "#F87171", 24))
            self.outcome_title.setText("Nothing was linked")
            denied = self.flow.browser_error or error_registry.show("SV-AUTH-023")
            self.outcome_words.setText(keep_code(denied.line()))
            self.outcome_button.setText("Try again")
        self.outcome_button.setAccessibleName(self.outcome_button.text())
        self.refresh_clocks()

    def show_form_error(self, error, animate):
        previous = getattr(self, "_shown_error", None)
        self._shown_error = error
        field = error.field if error is not None else ""
        for widget, name in ((self.email, "email"), (self.password, "password")):
            invalid = error is not None and (field == name or (field == "password" and error.code == "SV-AUTH-001"
                                                               and name == "email" and False))
            if bool(widget.property("invalid")) != invalid:
                widget.setProperty("invalid", invalid)
                widget.style().unpolish(widget)
                widget.style().polish(widget)
        if error is None:
            self.form_error.show_error(None)
            return
        if error is previous:
            return
        if animate and field in ("password", "email") and self.page_name == "sign_in":
            # the field shakes first (260 ms), then the line opens (200 ms)
            (self.shake_password if field == "password" else self.shake_email).start()
            target = self.password if field == "password" else self.email
            target.setFocus(Qt.FocusReason.OtherFocusReason)
            target.selectAll()
        else:
            self.form_error.show_error(error, animate)

    def show_create_error(self, error, animate):
        previous = getattr(self, "_shown_create_error", None)
        self._shown_create_error = error
        self.c_taken.setVisible(error is not None and error.code == "SV-AUTH-008")
        field_name = error.field if error is not None else ""
        lines = {"name": (self.c_name, self.c_name_error, self.c_name_help),
                 "email": (self.c_email, self.c_email_error, None),
                 "password": (self.c_password, self.c_password_error, self.c_password_help)}
        for name, (widget, line, helper) in lines.items():
            mine = error is not None and field_name == name
            mark_invalid(widget, mine)
            if helper is not None:
                helper.setVisible(not mine)
            if not mine:
                line.show_error(None)
        if error is None:
            self.create_error.show_error(None)
            return
        if error is previous:
            return
        if field_name in lines:
            self.create_error.show_error(None)
            widget, line, _ = lines[field_name]
            line.show_error(error, animate)
            if error.code and self.page_name == "create" and not widget.hasFocus():
                widget.setFocus(Qt.FocusReason.OtherFocusReason)   # the service's answer: to the field it's about
                widget.selectAll()
        else:
            self.create_error.show_error(error, animate)

    def left_field(self, name):
        """A field was left: its own problem shows now (never while typing)."""
        if self.page_name != "create" or self.flow.busy:
            return
        problem = self.flow.check_create_fields(self.c_name.text(), self.c_email.text(), self.c_password.text())
        value = {"name": self.c_name, "email": self.c_email, "password": self.c_password}[name].text()
        if problem is not None and problem.field == name and value:
            self.flow.create_error = problem
            self.flow.on_change()

    def edited_field(self, name):
        error = self.flow.create_error
        if error is not None and error.field in (name, ""):
            self.flow.create_error = None
            self.flow.on_change()
        if name == "password":
            self.caps.setVisible(caps_lock_on())

    def eventFilter(self, watched, event):
        if watched is getattr(self, "c_password", None) and event.type() in (QEvent.Type.FocusIn,
                                                                             QEvent.Type.KeyRelease):
            self.caps.setVisible(caps_lock_on())
        elif watched is getattr(self, "c_password", None) and event.type() == QEvent.Type.FocusOut:
            self.caps.hide()
        return super().eventFilter(watched, event)

    def submit_create(self):
        if self.flow.submit_create(self.c_name.text(), self.c_email.text(), self.c_password.text()):
            return
        self.focus_first()

    def username_edited(self, words):
        lower = words.lower()
        if lower != words:   # typed uppercase becomes lowercase at once, the cursor stays where it was
            at = self.username.cursorPosition()
            self.username.setText(lower)
            self.username.setCursorPosition(at)
        self.flow.username_edited()

    def submit_username(self):
        if not self.flow.submit_username(self.username.text()):
            self.username.setFocus(Qt.FocusReason.OtherFocusReason)

    def refresh_clocks(self):
        flow = self.flow
        seconds = flow.seconds_to_retry()
        self.offline_line.setText("Trying again…" if seconds in (None, 0) else
                                  f"Trying again in {seconds} second{'s' if seconds != 1 else ''}")
        left = flow.seconds_left()
        if left is not None:
            self.left_time.setText(clock_text(left))
        waiting = flow.waiting()
        if waiting and not flow.busy:
            words = f"Try again in {clock_text(waiting)}"
            if self.sign_in_button.text() != words:
                self.sign_in_button.setText(words)

    def submit(self):
        if self.flow.submit(self.email.text(), self.password.text()):
            return
        self.focus_first()

    def copy_code(self):
        QGuiApplication.clipboard().setText(self.flow.code or "")   # with its dash, as the website shows it
        self.copy.setText("Copied")
        QTimer.singleShot(1600, lambda: self.copy.setText("Copy"))

    def submit_reset(self):
        self.flow.submit_reset(self.r_email.text())

    def reset_edited(self, *_):
        if self.flow.reset_error is not None:
            self.flow.reset_error = None
            self.flow.on_change()

    def copy_url(self):
        QGuiApplication.clipboard().setText(self.flow.approve_url())
        self.copy_address.setText("Copied")
        QTimer.singleShot(1600, lambda: self.copy_address.setText("Copy address"))

    # Focus ------------------------------------------------------------------------------------------
    def focus_first(self):
        """The first empty field; on a screen without one, the screen itself, so that Enter (its main button)
        and Esc still work while no button shows a keyboard highlight (mouse first, the owner, build11)."""
        name = self.page_name
        if name == "sign_in":
            if self.flow.error is not None and self.flow.error.field == "email":
                self.email.setFocus()
            elif not self.email.text().strip():
                self.email.setFocus()
            elif not self.password.text():
                self.password.setFocus()
            else:
                self.rest()
        elif name == "welcome":
            self.rest()
        elif name == "setting_up":
            if self.flow.setup_error is not None:
                self.rest()
            elif self.slow.isVisible():
                self.rest()
        elif name == "ten_pcs":
            self.rest()
        elif name == "browser":
            self.rest()
        elif name == "outcome":
            self.rest()
        elif name == "create":
            error = self.flow.create_error
            targets = {"name": self.c_name, "email": self.c_email, "password": self.c_password}
            if error is not None and error.field in targets:
                targets[error.field].setFocus()
                return
            for widget in (self.c_name, self.c_email, self.c_password):
                if not widget.text().strip():
                    widget.setFocus()
                    return
            self.rest()
        elif name == "check_email":
            if self.flow.code_entry:
                self.code_boxes.step(len(self.code_boxes.code()))
            else:
                self.rest()
        elif name == "check_stopped":
            self.rest()
        elif name == "username":
            self.username.setFocus()
            self.username.end(False)
        elif name == "reset":
            self.r_email.setFocus()
            self.r_email.end(False)
        elif name == "reset_sent":
            self.rest()

    def rest(self):
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            main = {"welcome": self.create, "setting_up": self.setup_retry, "ten_pcs": self.pcs_retry,
                    "outcome": self.outcome_button, "check_email": self.opened_link,
                    "check_stopped": self.stopped_sign_in, "reset_sent": self.reset_sent_back}.get(self.page_name)
            if self.page_name == "sign_in":
                self.submit()
                return
            if self.page_name == "create":
                self.submit_create()
                return
            if self.page_name == "username":
                self.submit_username()
                return
            if self.page_name == "reset":
                self.submit_reset()
                return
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
        rows = [page.layout().itemAt(i).widget() for i in range(page.layout().count())]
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
        self.password.conceal()
        self.c_password.conceal()
        super().hideEvent(event)


class CardFrame(QFrame):
    """The card the forms sit on: exactly its form plus padding tall (a plain QFrame asked for more)."""

    def sizeHint(self):   # noqa: N802 - Qt's name
        return self.layout().sizeHint() if self.layout() is not None else super().sizeHint()

    def minimumSizeHint(self):   # noqa: N802
        return self.layout().minimumSize() if self.layout() is not None else super().minimumSizeHint()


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
        page = self.currentWidget()
        return page.sizeHint() if page is not None else super().sizeHint()

    def minimumSizeHint(self):   # noqa: N802
        page = self.currentWidget()
        return page.minimumSizeHint() if page is not None else super().minimumSizeHint()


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
