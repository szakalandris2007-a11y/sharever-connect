"""The early-test welcome at the top of Home (round 2: the hero card), and ☰ → Report a problem.

Closing the welcome hides it until the next app update. Report a problem never sends anything: it copies
the note to the clipboard or saves it with the diagnostics on this PC.
"""

import platform

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from ..components import Dialog, Emblem, IconButton, button, card, label, show_if
from ..device_protocol import AGENT_VERSION
from ..painting import ends_painters

DISCORD = "uborka.a"     # where testers reach the maker; "" hides the name and its Copy button
WELCOME = ("Hey, welcome to Sharever! 🦖 This is an early test version, built by one person and tested by a few "
           "brave friends. Things might break. If something goes wrong, message me on "
           "Discord ({discord}) or use ☰ → Report a problem. I'm building this with you. Have fun out there!")
WELCOME_NO_DISCORD = WELCOME.replace("message me on Discord ({discord}) or use", "use")


def welcome_key(version=AGENT_VERSION):
    """The key Close remembers: one per app version, so the welcome comes back after an update."""
    parts = [int(part) for part in version.split(".")[:3]]
    return f"welcome-{parts[1] % 100:02d}{parts[2] % 100:02d}"


def welcome_text(discord=DISCORD):
    return WELCOME.format(discord=discord) if discord else WELCOME_NO_DISCORD


class WelcomeCard(QWidget):
    """A small, warm card at the top of Home, with an × to close it."""

    def __init__(self, ctx, discord=DISCORD):
        super().__init__()
        self.ctx, self.discord = ctx, discord
        frame, layout = card(spacing=8, margins=(18, 12, 12, 12))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        line = QHBoxLayout()
        line.setSpacing(10)
        self.text = label(welcome_text(discord), "body", wrap=True)
        font = self.text.font()
        font.setFamilies([*font.families(), "Segoe UI Emoji"])   # the dinosaur in colour, not a box
        self.text.setFont(font)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        line.addWidget(self.text, 1)
        # Mossort review: an × on the right, no Copy (the words stay selectable, the Discord name with them).
        self.close = IconButton("Close", "Close the welcome message", self.dismiss)
        line.addWidget(self.close, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(line)
        self.refresh()

    def refresh(self):
        ui = getattr(self.ctx, "ui", None)
        show_if(self, ui is not None and welcome_key() not in tuple(ui.holiday_dismissed))

    def dismiss(self):
        ui = getattr(self.ctx, "ui", None)
        if ui is not None:
            kept = [item for item in tuple(ui.holiday_dismissed) if not item.startswith("welcome-")][-39:]
            ui.set(holiday_dismissed=(*kept, welcome_key()))
        self.setVisible(False)


# Round 2's hero card on Home: the owner's own words (the copy rule's "I").
HERO_EYEBROW = "Early test"
HERO_TITLE = "Hey, welcome aboard! 🦖"   # a T. rex: not a wave (build12), not the four-legged sauropod (build13)
BACK_TITLE = "Welcome back 🦖"


def returning(ctx):
    ui = getattr(ctx, "ui", None)
    return ui is not None and bool(getattr(ui, "hosted", False) or getattr(ui, "invited", False))


def hero_title(ctx):
    """The hero's welcome: a first hello, or "Welcome back" (with the account's name) once this PC has hosted
    a world or invited a friend (build13 plan, Home)."""
    if not returning(ctx):
        return HERO_TITLE
    device = getattr(ctx, "device", None)
    name = getattr(device, "account_name", None) if device is not None else None
    name = " ".join(str(name).split())[:24] if name else ""
    return f"Welcome back, {name} 🦖" if name else BACK_TITLE


HERO_LINE = "Play with your friends on your own PCs. No rented servers, no worries."
# the owner's voice, shorter (21 Dec: "more visuals, less text"); the Report a problem button sits under it.
HERO_NOTE = "Early test, made by me alone. If something breaks, tell me and I'll try to fix it."


def hero_line(ctx):
    """Under the welcome: what Sharever is, or for a returning player the world running here or the last one."""
    if not returning(ctx):
        return HERO_LINE
    view = getattr(ctx, "view", None)
    running = view is not None and getattr(view, "running", False)
    title = view.world_title() if running and hasattr(view, "world_title") else None
    if title:
        return f"{' '.join(title.split())[:60]} is running on this PC."
    last = getattr(ctx.ui, "last_world", None)
    if last:
        return f"Your last world: {last}. Pick up where you left off."
    return HERO_LINE

# art-hero-scene (560 x 232, "Hills at sunset"): a sun and three ranges of hills, drawn from these paths.
SCENE_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 560 232" width="560" height="232">
<defs><radialGradient id="sun" cx=".5" cy=".5" r=".5">
<stop offset="0" stop-color="#E5202E" stop-opacity=".55"/><stop offset=".6" stop-color="#E5202E" stop-opacity=".16"/>
<stop offset="1" stop-color="#E5202E" stop-opacity="0"/></radialGradient></defs>
<circle cx="330" cy="96" r="150" fill="url(#sun)"/>
<circle cx="330" cy="96" r="44" fill="#E5202E" opacity=".5"/>
<path d="M40 232 150 132 214 178 290 96 372 170 436 120 560 208V232z" fill="#3A0D12"/>
<path d="M0 232 96 176 190 204 300 158 420 200 560 150V232z" fill="#24080B"/>
<path d="M0 232 140 212 300 224 460 204 560 216V232z" fill="#140506"/>
</svg>"""
SCENE_SIZE = (560, 232)
# Where the dinos stand, from the card's bottom-right corner (design review): the rex 214 px at right 36,
# bottom -6 (its feet just past the edge); the bronto 104 px at right 250, bottom 34.
REX = (36, -6, 214)       # right, bottom, size
BRONTO = (250, 34, 104)
SHADE = "#2A0A0E"         # the soft dark red across the card's right half
ART_ROOM = 820            # narrower than this, the words get the whole card and the hills step aside
ART_KEEPS = 400           # the card's right side the words leave to the dinos (the bronto starts 354 px in)
WORDS_MIN = 470
TEXT_RIGHT = 532        # the words' right edge on the card, for their scrim (design call, round 3)
WORDS_MAX = 560          # round 3 art: the words' column never grows past this


class HeroCard(QFrame):
    """The hero card itself: its words on the left, and behind them on the right a soft red shade, the
    sunset hills (560 px wide, full height, on the bottom edge) and a bronto and a rex. The picture is
    drawn once per size, 1:1 in device pixels, like the emblems."""

    _pictures = {}
    _scene = None

    def __init__(self):
        super().__init__()
        self.setObjectName("hero")
        self.setAccessibleName("Hills at sunset")
        self.art_shown = True
        from .. import hero_art
        if hero_art.ART != "current":
            self.setMinimumHeight(232)   # round 3: at least as tall as the art, otherwise as tall as the words

    @classmethod
    def scene(cls):
        if cls._scene is None:
            cls._scene = QSvgRenderer(QByteArray(SCENE_SVG.encode("utf-8")))
        return cls._scene

    @ends_painters
    def picture(self):
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), ratio)
        picture = self._pictures.get(key)
        if picture is None:
            if len(self._pictures) > 16:
                self._pictures.clear()
            picture = QPixmap(self.size() * ratio)
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            painter = QPainter(picture)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self.draw(painter)
            painter.end()
            self._pictures[key] = picture
        return picture

    def draw(self, painter):
        width, height = self.width(), self.height()
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 15, 15)
        painter.setClipPath(shape)
        # The card's own colour to dark red across the right half, dithered so it shows no stripes.
        from ..theme import dithered_gradient
        from ..components import SURFACES
        ratio = painter.device().devicePixelRatioF()
        half_w, full_h = round(width / 2 * ratio), round(height * ratio)
        shade = dithered_gradient(half_w, full_h, QPointF(0, 0), QPointF(half_w, 0),
                                  ((0, SURFACES["hero"]), (1, SHADE)))
        shade.setDevicePixelRatio(ratio)
        painter.drawImage(QPointF(width / 2, 0), shade)
        scene_w, scene_h = SCENE_SIZE
        self.scene().render(painter, QRectF(width - scene_w, height - scene_h, scene_w, scene_h))
        for emblem, (right, bottom, size) in (("bronto", BRONTO), ("rex", REX)):
            box = QRectF(width - right - size, height - bottom - size, size, size)
            Emblem.renderer(emblem, False).render(painter, box)

    @ends_painters
    def paintEvent(self, event):
        super().paintEvent(event)   # the card's own background and border
        if self.art_shown:
            from .. import hero_art
            from ..theme import blit
            if hero_art.ART == "current":
                blit(QPainter(self), self.picture())
                return
            art = hero_art.picture(hero_art.ART, "home", self.width(), self.height(), self.devicePixelRatioF(),
                                   TEXT_RIGHT)
            if art is not None:
                blit(QPainter(self), art)


class WelcomeHero(QWidget):
    """Home's hero card: an eyebrow, the welcome, one line on what Sharever is, the owner's note, Start a world and
    Report a problem, with the hills on the right."""

    def __init__(self, ctx, start, report):
        super().__init__()
        self.ctx = ctx
        self.card = HeroCard()
        self.art = self.card   # the picture lives in the card's own painting
        layout = QHBoxLayout(self.card)
        layout.setContentsMargins(32, 24, 32, 24)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.card)
        self.words_box = QWidget()
        words = QVBoxLayout(self.words_box)
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(8)
        self.eyebrow = label(HERO_EYEBROW.upper(), "eyebrow")
        self.eyebrow.setObjectName("eyebrow")
        words.addWidget(self.eyebrow)
        self.title = label(hero_title(ctx), "hero-title", wrap=True)
        font = self.title.font()
        font.setFamilies([*font.families(), "Segoe UI Emoji"])   # the dinosaur in colour, not a box
        self.title.setFont(font)
        words.addWidget(self.title)
        self.line = label(hero_line(ctx), "page-subtitle", wrap=True)
        words.addWidget(self.line)
        self.note = label(HERO_NOTE, "muted", wrap=True)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        words.addWidget(self.note)
        words.addSpacing(10)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.start = button("Start a world", start, "primary", "Play")
        self.report = button("Report a problem", report, "secondary", "bug")
        for big in (self.start, self.report):
            big.setProperty("scale", "hero")   # 44 px, 15 px semibold (design review)
        buttons.addWidget(self.start)
        buttons.addWidget(self.report)
        buttons.addStretch(1)
        words.addLayout(buttons)
        layout.addWidget(self.words_box, 1)
        layout.addStretch(0)

    def refresh_title(self):
        view = getattr(self.ctx, "view", None)
        ui = getattr(self.ctx, "ui", None)
        if view is not None and ui is not None and getattr(view, "running", False) and hasattr(view, "world_title"):
            name = " ".join(str(view.world_title() or "").split())[:80]
            if name and name != getattr(ui, "last_world", None):
                ui.set(last_world=name)   # Welcome back names it next time
        for widget, text in ((self.title, hero_title(self.ctx)), (self.line, hero_line(self.ctx))):
            if widget.text() != text:
                widget.setText(text)

    def art_visible(self):
        return self.card.art_shown

    def resizeEvent(self, event):
        super().resizeEvent(event)
        shown = self.width() >= ART_ROOM
        from .. import hero_art
        if hero_art.ART != "current":
            words = WORDS_MAX if shown else 16_777_215   # round 3: the words keep their width, the art goes under
        else:
            words = max(WORDS_MIN, self.width() - ART_KEEPS) if shown else 16_777_215
        self.words_box.setMaximumWidth(words)
        if shown != self.card.art_shown:
            self.card.art_shown = shown
            self.card.update()


def report_text(note, summary=None):
    """What Copy puts on the clipboard: the player's words and the app and Windows versions, and with
    ``summary`` the Diagnostics checks, redacted (no names, paths, addresses, keys or e-mails)."""
    text = (f"{note.strip() or '(no description)'}\n\n— Sharever Connect {AGENT_VERSION} · "
            f"Windows {platform.release()} ({platform.version()})")
    if summary:
        from ..reports import MAX_DIAGNOSTICS, redact
        text += "\n\nDiagnostics:\n" + redact(summary)[:MAX_DIAGNOSTICS]
    return text


class ReportDialog(Dialog):
    """☰ → Report a problem: a short note to copy, plus Save diagnostics. Nothing is sent."""

    def __init__(self, parent, save_diagnostics=None, discord=DISCORD, diagnostics_text=None):
        super().__init__(parent, "Report a problem",
                         "Write what happened and what you expected. Copy puts it on your clipboard to paste "
                         + (f"to {discord} on Discord" if discord else "wherever you report it")
                         + ". Save diagnostics adds Connect's logs as a file you can attach. Nothing is sent "
                           "anywhere by Connect.", confirm="Copy", cancel="Close")
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("For example: I pressed Join on my friend’s world and ARK opened, but the world wasn’t "
                                     "in the list.")
        self.note.setMinimumHeight(120)
        self.body.addWidget(self.note)
        # Until reports go straight to sharever.app: Copy can carry the Diagnostics checks too, redacted, so one
        # paste has what a fix needs.
        self.diagnostics_text = diagnostics_text
        self.attach = None
        if diagnostics_text is not None:
            self.attach = QCheckBox("Add a diagnostics summary (no names, paths or addresses)")
            self.attach.setChecked(True)
            self.body.addWidget(self.attach)
        self.saver = save_diagnostics
        if save_diagnostics is not None:
            save = button("Save diagnostics…", lambda checked=False: save_diagnostics(), "secondary", "Download")
            self.actions.insertWidget(1, save)
        self.confirm_button.clicked.disconnect()
        self.confirm_button.clicked.connect(self.copy)

    def copy(self):
        summary = None
        if self.attach is not None and self.attach.isChecked():
            try:
                summary = self.diagnostics_text()
            except Exception:   # noqa: BLE001 - the note still copies
                summary = None
        QGuiApplication.clipboard().setText(report_text(self.note.toPlainText(), summary))
        self.confirm_button.setText("Copied")
        QTimer.singleShot(1500, self, lambda: self.confirm_button.setText("Copy"))
