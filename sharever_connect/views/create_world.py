"""Worlds step 2: New world, in three steps (Worlds plan rev35, boards 01-11).

Name and map, How it plays, Who plays; a preview card beside them follows every choice. Nothing goes to the
server until Create world: then one worlds/create with this PC as the host (a new crew first, when one is
asked for), and the invites one by one after it. worlds/create has no repeat guard on the server, so when an
answer doesn't come Connect reads the world list before it tries again: a double click or a slow answer never
makes two worlds. Then the world's page opens with "World created. One more step before you can play." and
Get this PC ready as its main button.
"""

import logging
import time
from dataclasses import dataclass, field, replace

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout,
                               QLineEdit, QRadioButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ..ark_catalog import NEW_WORLD
from ..components import Dialog, SettingRow, Toggle, button, card, icon_pixmap, label, show_if
from ..pages import header, page
from .common import WORLDS

log = logging.getLogger(__name__)

NAME_LIMIT = 60
COUNTER_FROM = 50
FRIENDS_LIMIT = 20
WORLDS_LIMIT = 50
ANSWER_WAIT_MS = 20_000     # no answer by then: read the list before trying again
STILL_WORKING_MS = 10_000
SEARCH_FROM = 8             # more friends than this: a search field over the list

STEPS = ("Name and map", "How it plays", "Who plays")
PAID_NOTE = "Everyone who joins needs this expansion in ARK. Sharever doesn’t unlock it."
MAP_NOTE = "The map can’t be changed after the first start."
NAME_MISSING = "Give your world a name."
# build13 (András): three ways to play. Each is only a starting point: Adjust settings opens every setting.
STYLES = (("defaults", "Game defaults", "Vanilla ARK, just like out of the box.", "Worlds", "1× experience, taming and harvest"),
          ("pvp1000", "1000x PvP", "Everything 1000× faster, PvP on, wild dinos up to level 300.", "Rocket",
           "1000× experience, taming and harvest"),
          ("custom", "Custom", "Start from the game’s defaults and set every setting yourself.", "gear", "Every setting open, from the start"))
STYLE_PVE = {"defaults": True, "pvp1000": False, "custom": True}   # where PvE starts for each
ADJUST_TITLE = "Adjust settings"
PVE_TEXT = "On by default. Players can’t damage each other’s dinos and buildings. Turn off for PvP."
FAMILY_TEXT = "On by default. Friends who borrow the game through Family Sharing can join."
LATER_TEXT = "You can change all of this later in Settings."
# build13 (András): three choices, one at a time. Only the crew gets the save.
SOLO_CHOICE = ("Only me", "Just you. Nobody else can see or join it. It runs on your PC.")
FRIENDS_CHOICE = ("Me and friends I invite",
                  "Friends you invite can join and play. The save stays with you, and it runs on your PC.")
PRIVACY = {"solo": "private", "friends": "invite", "crew": "crew"}
CREW_CHOICE = "My crew"
CREW_TEXT = "Everyone in {crew} can play. Any crew PC can host it and continue from the newest save."
PICK_FRIENDS = "Pick friends now, or invite them later on the People tab."
NO_FRIENDS = "No friends yet. You can invite people later from the world’s People tab."
OFFLINE_TEXT = ("You appear offline, and a PC that appears offline can’t host. Go online to create this "
                "world.")
PREVIEW_NOTE = "This is how it shows up in Worlds, for you and for the people you pick."
CREATED_LINE = "World created. One more step before you can play."
FULL_TEXT = "You have 50 worlds, the most one account can have. Delete one to make room."


# What is being made ------------------------------------------------------------------------------------
@dataclass
class Draft:
    name: str = ""
    map_name: str = "The Island"
    style: str = "defaults"
    pve: bool = True
    family: bool = True
    who: str = "friends"          # "solo", "friends" or "crew"
    friends: tuple = ()           # user ids
    crew_id: str = ""
    crew_name: str = ""           # a crew made with the world (no crew yet)
    edits: tuple = ()             # ((key, typed value), ...): settings moved away from the preset
    mods: tuple = ()              # ((workshop id, name, enabled), ...) in load order

    def touched(self):
        return self != Draft()


def clean_name(text):
    return " ".join(str(text or "").split())


def map_id(map_name):
    from ..ark_worlds import MAPS
    return next((key for key, value in MAPS.items() if value[0] == map_name), "TheIsland")


def name_problem(name, taken=()):
    """What's wrong with a world name, or ""."""
    name = clean_name(name)
    if not name:
        return NAME_MISSING
    if len(name) > NAME_LIMIT:
        return f"Keep the name to {NAME_LIMIT} characters."
    if "|" in name or any(ord(ch) < 32 or 0x7F <= ord(ch) < 0xA0 for ch in name):
        return "Leave out the | sign and other special characters."   # sharever.app refuses them
    same = next((clean_name(other) for other in taken if clean_name(other).casefold() == name.casefold()), None)
    if same:
        return f"You already have a world called {same}. Pick another name so you can tell them apart."
    return ""


def style_words(style):
    return next(item[1] for item in STYLES if item[0] == style)


def style_settings(style):
    """The preset's own values, before the switches and the player's edits."""
    from ..ark_catalog import PVP_1000
    return dict(PVP_1000) if style == "pvp1000" else {}


def adjusted(draft):
    """True once the player moved anything away from the chosen preset (PvE included)."""
    return draft.style != "custom" and (bool(draft.edits) or draft.pve != STYLE_PVE.get(draft.style, True))


def play_words(draft):
    words = style_words(draft.style)
    return f"{words}, adjusted" if adjusted(draft) else words


def who_words(draft, crews=()):
    if draft.who == "crew":
        if draft.crew_name:
            return clean_name(draft.crew_name)
        return next((crew.name for crew in crews if crew.crew_id == draft.crew_id), "My crew")
    if draft.who == "solo":
        return "Only me"
    count = len(draft.friends)
    return "Me and friends I invite" if not count else f"Me and {count} friend" + ("" if count == 1 else "s")


def preview_lines(draft, crews=()):
    """The preview card's four lines: map, play style, who plays, where it runs."""
    return [("Worlds", draft.map_name),
            ("Rocket", f"{'PvE' if draft.pve else 'PvP'} · {play_words(draft)}" + mods_tail(draft.mods)),
            ("Users", who_words(draft, crews)),
            ("Pcs", "Hosted on this PC")]


def mods_tail(mods):
    used = sum(1 for _id, _title, on in mods if on)
    return f" · {used} mod" + ("" if used == 1 else "s") if used else ""


def request_body(draft, crew_id=None):
    """The worlds/create body: everything in one call, with this PC as the host."""
    settings = dict(NEW_WORLD)
    settings.update({"serverPVE": bool(draft.pve), "AllowSharedConnections": bool(draft.family),
                     "EnablePvPGamma": True, "DisablePvEGamma": False, "ShowFloatingDamageText": True})
    settings.update(style_settings(draft.style))
    settings.update(dict(draft.edits))
    from ..ark_catalog import typed_settings
    settings, _problems = typed_settings(settings)   # typed as the site wants them (build13: a 400 on "True")
    body = {"name": clean_name(draft.name), "mapId": map_id(draft.map_name),
            "privacy": PRIVACY.get(draft.who, "invite"), "preset": "custom",   # the site's word for "values sent"
            "settings": settings, "hostThisDevice": True}
    if draft.mods:
        body["mods"] = [{"id": mod_id, "label": clean_name(title)[:80], "enabled": bool(on)} if clean_name(title)
                        else {"id": mod_id, "enabled": bool(on)} for mod_id, title, on in draft.mods]
    if draft.who == "crew" and crew_id:
        body["crewId"] = crew_id
    return body


def mods_words(mods):
    used = sum(1 for _id, _title, on in mods if on)
    if not mods:
        return "None. Add Workshop mods by ID or link"
    words = f"{used} mod" + ("" if used == 1 else "s")
    off = len(mods) - used
    return words + (f", {off} off" if off else "")


def appears_offline(ctx):
    social = getattr(ctx, "social", None)
    return getattr(getattr(social, "session", None), "appear_offline", None) is True


def friends_of(ctx):
    social = getattr(ctx, "social", None)
    friends = getattr(getattr(social, "friends", None), "friends", ()) or ()
    return tuple(person for person in friends if getattr(person, "user_id", ""))


def crews_of(ctx):
    social = getattr(ctx, "social", None)
    return tuple(getattr(social, "crews", ()) or ())


# Small pieces ---------------------------------------------------------------------------------------------
class Dots(QWidget):
    """Three dots, the current one a wide bar (boards 01, 04, 06); no "Step 1 of 3" words."""

    def __init__(self):
        super().__init__()
        self.current = 0
        self.setFixedSize(92, 12)
        self.setAccessibleName("Step 1 of 3")

    def set(self, index):
        self.current = index
        self.setAccessibleName(f"Step {index + 1} of 3")
        self.update()

    def paintEvent(self, _event):
        from ..theme import color
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        x = 0.0
        for index in range(3):
            wide = index == self.current
            painter.setBrush(color("accent") if wide else color("muted"))
            width = 34.0 if wide else 10.0
            painter.drawRoundedRect(QRectF(x, 1, width, 10), 5, 5)
            x += width + 8


class PickFrame(QFrame):
    """A Who plays card: a press anywhere on it that no control of its own takes picks its option."""

    choice = None

    def mousePressEvent(self, event):   # noqa: N802
        if self.choice is not None and event.button() == Qt.MouseButton.LeftButton:
            self.choice.setChecked(True)
            event.accept()
            return
        super().mousePressEvent(event)


from ..map_tiles import PickOnPress  # noqa: E402


class ChoiceCard(PickOnPress, QAbstractButton):
    """A selectable card: its words are child widgets, the frame and check are painted (boards 04, 06)."""

    def __init__(self, name):
        super().__init__()
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("choiceCard")
        self.setAccessibleName(name)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(22, 20, 22, 20)
        self.box.setSpacing(8)
        self.toggled.connect(lambda _on: self.update())

    def sizeHint(self):   # noqa: N802
        return self.box.sizeHint()

    def minimumSizeHint(self):   # noqa: N802
        return self.box.minimumSize()

    def paintEvent(self, _event):
        from ..theme import color
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        chosen = self.isChecked()
        pen = color("accent") if chosen else color("glassBorder")
        if not chosen and self.underMouse():
            pen = QColor(pen)
            pen.setAlpha(min(255, pen.alpha() + 60))   # a calm lighter border under the pointer
        from PySide6.QtGui import QPen
        painter.setPen(QPen(pen, 2 if chosen else 1))
        painter.setBrush(color("solidCard"))
        painter.drawRoundedRect(rect, 14, 14)


class StyleCard(ChoiceCard):
    def __init__(self, key, title, words, icon_name, values):
        super().__init__(title)
        self.key = key
        tile = label("", "muted")
        tile.setObjectName("toastTile")
        tile.setFixedSize(40, 40)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setPixmap(icon_pixmap(icon_name, "accentHighlight", 20))
        self.box.addWidget(tile)
        self.box.addWidget(label(title, "card-title"))
        self.box.addWidget(label(words, "small", wrap=True))
        # One wrapping line, not three columns of numbers: nothing is cut in a narrow card (build13).
        self.box.addSpacing(4)
        self.box.addWidget(label(values, "row-title", wrap=True))
        self.box.addStretch()
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)


PREVIEW_WIDE, PREVIEW_NARROW = 340, 280   # the preview column; narrower in a mid-size window
SIDE_BY_SIDE = 960     # page width under which the preview is hidden
NARROW_PREVIEW = 1180  # page width under which the preview column is the narrow one


def preview_layout(width):
    """(shown beside the form?, preview width) for the page's width: nothing runs past the window (build13).
    Under SIDE_BY_SIDE the preview is hidden."""
    if width < SIDE_BY_SIDE:
        return False, PREVIEW_WIDE
    return True, PREVIEW_NARROW if width < NARROW_PREVIEW else PREVIEW_WIDE


class Steps(QWidget):
    """The flow's three steps, one shown at a time. Not a QStackedWidget: that one measures its hidden pages
    too, so after a tall step (every setting open) the next one kept the height and spread out, with a gap
    where the friend list should be (build13 shots). Hidden widgets take no room in a box layout."""

    def __init__(self):
        super().__init__()
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.steps = []
        self.index = 0

    def addWidget(self, widget):   # noqa: N802
        self.box.addWidget(widget)   # parented first: shown before, the step opened as a window of its own
        if self.steps:
            widget.hide()
        self.steps.append(widget)

    def count(self):
        return len(self.steps)

    def widget(self, index):
        return self.steps[index]

    def currentIndex(self):   # noqa: N802
        return self.index

    def currentWidget(self):   # noqa: N802
        return self.steps[self.index] if self.steps else None

    def setCurrentIndex(self, index):   # noqa: N802
        self.index = index
        for number, step in enumerate(self.steps):
            step.setVisible(number == index)


class Preview(QFrame):
    """YOUR WORLD SO FAR: the map's picture, the name and four lines (boards 01-06)."""

    PICTURE = 180

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.setFixedWidth(PREVIEW_WIDE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 20)
        layout.setSpacing(10)
        self.picture = _MapPicture(self.PICTURE)
        layout.addWidget(self.picture)
        words = QVBoxLayout()
        words.setContentsMargins(22, 6, 22, 0)
        words.setSpacing(10)
        self.name = label("New world", "card-title", wrap=True)
        words.addWidget(self.name)
        self.lines = []
        for _ in range(4):
            row = QHBoxLayout()
            row.setSpacing(10)
            mark = label("", "muted")
            mark.setFixedSize(18, 18)
            text = label("", "small", wrap=True)
            row.addWidget(mark)
            row.addWidget(text, 1)
            words.addLayout(row)
            self.lines.append((mark, text))
        layout.addLayout(words)

    def show_draft(self, draft, crews=()):
        self.name.setText(clean_name(draft.name) or "New world")
        self.picture.set_map(draft.map_name)
        for (mark, text), (icon_name, words) in zip(self.lines, preview_lines(draft, crews)):
            mark.setPixmap(icon_pixmap(icon_name, "secondary", 16))
            text.setText(words)

    def texts(self):
        return [self.name.text()] + [text.text() for _mark, text in self.lines]


class _MapPicture(QWidget):
    def __init__(self, height):
        super().__init__()
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.map_name = ""
        self.art = None

    def set_map(self, map_name):
        if map_name == self.map_name:
            return
        from .. import map_art
        from ..map_tiles import _Picture
        self.map_name = map_name
        self.art = _Picture(self, "card", map_art.card_key(map_name))   # a new picture fades in over the old
        self.update()

    def paintEvent(self, _event):
        if self.art is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        # Inside the card's 1 px border on whole device pixels, its corners following the card's (16 px), so
        # the picture never shows past the frame at 125 or 150 % (build13: "a tiny bit sticks out").
        import math
        ratio = self.devicePixelRatioF() or 1.0
        inset = math.ceil(ratio) / ratio
        clip = QPainterPath()
        clip.addRoundedRect(rect.adjusted(inset, inset, -inset, 16), 16 - inset, 16 - inset)
        painter.setClipPath(clip)
        self.art.draw(painter, rect)


# The page -------------------------------------------------------------------------------------------------
class CreateWorldView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.draft = Draft()
        self.step = 0
        self.creating = False
        self.started_at = 0.0
        self.attempt = None
        self.setObjectName("page")
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.back_link = button("Worlds", self.close_flow, "link", "Back")
        self.back_link.setAccessibleName("Back to Worlds")
        layout.addWidget(self.back_link, 0, Qt.AlignmentFlag.AlignLeft)
        header(layout, "New world")

        columns = QHBoxLayout()
        columns.setSpacing(28)
        self.columns = columns
        self.form, form = card(spacing=18, margins=(32, 28, 32, 28))
        self.step_title = label(STEPS[0], "panel-title")
        form.addWidget(self.step_title)
        self.pages = Steps()
        self.pages.addWidget(self.build_name_step())
        self.pages.addWidget(self.build_play_step())
        self.pages.addWidget(self.build_who_step())
        form.addWidget(self.pages)
        self.problem = label("", "field-error", wrap=True)
        self.problem.hide()
        form.addWidget(self.problem)
        footer = QHBoxLayout()
        self.dots = Dots()
        footer.addWidget(self.dots, 0, Qt.AlignmentFlag.AlignVCenter)
        footer.addStretch()
        self.back_button = button("Cancel", self.go_back, "secondary")
        self.next_button = button("Continue", self.go_on, "primary", "Chevron")
        self.next_button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)   # the chevron after the word
        for control in (self.back_button, self.next_button):
            control.setProperty("scale", "large")
        footer.addWidget(self.back_button)
        footer.addWidget(self.next_button)
        form.addLayout(footer)
        columns.addWidget(self.form, 1)

        side = QVBoxLayout()
        side.setSpacing(12)
        self.side = side
        self.preview_eyebrow = label("YOUR WORLD SO FAR", "eyebrow")
        side.addWidget(self.preview_eyebrow)
        self.preview = Preview()
        side.addWidget(self.preview)
        note = label(PREVIEW_NOTE, "small", wrap=True)
        note.setFixedWidth(PREVIEW_WIDE)
        self.preview_note = note
        side.addWidget(note)
        side.addStretch()
        columns.addLayout(side)
        layout.addLayout(columns)
        layout.addStretch()
        self.still = QTimer(self)
        self.still.setSingleShot(True)
        self.still.timeout.connect(lambda: self.next_button.setText("Still working…") if self.creating else None)
        self.show_step(0)

    # Steps
    def build_name_step(self):
        step = QWidget()
        box = QVBoxLayout(step)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        box.addWidget(label("World name", "row-title"))
        self.name_field = QLineEdit()
        self.name_field.setPlaceholderText("Island Crew")
        self.name_field.setMaxLength(NAME_LIMIT)
        self.name_field.setAccessibleName("World name")
        self.name_field.textChanged.connect(self.name_changed)
        self.name_field.returnPressed.connect(self.go_on)
        box.addWidget(self.name_field)
        self.counter = label("", "small")
        self.counter.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.counter.hide()
        box.addWidget(self.counter)
        box.addSpacing(8)
        box.addWidget(label("Map", "row-title"))
        from ..map_tiles import MapTile, map_names
        self.tiles = {}
        for name in map_names():
            tile = MapTile(name)
            tile.toggled.connect(lambda on, n=name: on and self.pick_map(n))
            self.tiles[name] = tile
        from ..map_tiles import MapGrid
        self.map_grid = MapGrid(self.tiles.values())
        box.addWidget(self.map_grid)
        self.paid_note = label(PAID_NOTE, "small", wrap=True)
        self.paid_note.hide()
        self.tiles["The Island"].setChecked(True)
        box.addWidget(self.paid_note)
        box.addWidget(label(MAP_NOTE, "small", wrap=True))
        box.addStretch()
        return step

    def build_play_step(self):
        step = QWidget()
        box = QVBoxLayout(step)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(14)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.styles = {}
        for key, title, words, icon_name, values in STYLES:
            choice = StyleCard(key, title, words, icon_name, values)
            choice.toggled.connect(lambda on, k=key: on and self.pick_style(k))
            row.addWidget(choice, 1)
            self.styles[key] = choice
        self.styles["defaults"].setChecked(True)
        box.addLayout(row)
        self.pve = Toggle("PvE")
        self.pve.setChecked(True)
        self.pve.toggled.connect(lambda on: self.change(pve=bool(on)))
        self.family = Toggle("Steam Family Sharing")
        self.family.setAccessibleName("Steam Family Sharing for the new world")   # not Settings' own switch
        self.family.setChecked(True)
        self.family.toggled.connect(lambda on: self.change(family=bool(on)))
        for title, words, control in (("PvE", PVE_TEXT, self.pve), ("Steam Family Sharing", FAMILY_TEXT,
                                                                       self.family)):
            setting = SettingRow(title, words)
            setting.controls.addWidget(control)
            box.addWidget(setting)
        # Every setting, starting from the chosen preset (built the first time it opens).
        from ..components import FoldCard
        self.adjust_body = QWidget()
        self.adjust_box = QVBoxLayout(self.adjust_body)
        self.adjust_box.setContentsMargins(0, 8, 0, 0)
        self.editor = None
        self.adjust = FoldCard("gear", ADJUST_TITLE, "Every setting, starting from Game defaults", rows=[self.adjust_body])
        self.adjust.toggled.connect(lambda on: on and self.ensure_editor())
        box.addWidget(self.adjust)
        # Steam Workshop mods, in load order (build13, András: "adding mods wasn't in the flow").
        from .mod_picker import ModPicker
        self.mod_picker = ModPicker()
        self.mod_picker.changed.connect(lambda mods: (self.change(mods=mods),
                                                      self.mods_card.set_summary(mods_words(mods))))
        self.mods_card = FoldCard("puzzle", "Mods", mods_words(()), rows=[self.mod_picker])
        box.addWidget(self.mods_card)
        box.addWidget(label(LATER_TEXT, "small", wrap=True))
        box.addStretch()
        return step

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.fit_columns(self.width())

    def fit_columns(self, width):
        beside, preview = preview_layout(width)
        # A narrow window gives all of itself to the form: the preview would only sit below it, out of sight
        # (and a box layout stacking two height-for-width columns squeezed the form under its minimum).
        for part in (self.preview_eyebrow, self.preview, self.preview_note):
            if part.isHidden() == beside:
                part.setVisible(beside)
        if self.preview.width() != preview:
            self.preview.setFixedWidth(preview)
            self.preview_note.setFixedWidth(preview)

    def ensure_editor(self):
        if self.editor is None:
            from .settings_editor import SettingsEditor
            self.editor = SettingsEditor(map_id(self.draft.map_name), style_settings(self.draft.style),
                                         dict(self.draft.edits))
            self.editor.changed.connect(lambda edits: self.change(edits=tuple(sorted(edits.items()))))
            self.adjust_box.addWidget(self.editor)
        return self.editor

    def pick_style(self, style):
        """Another starting point: its PvE, its values, no edits; Custom opens the editor."""
        if not hasattr(self, "adjust"):
            self.change(style=style)   # still being built
            return
        self.pve.blockSignals(True)
        self.pve.setChecked(STYLE_PVE.get(style, True))
        self.pve.blockSignals(False)
        self.change(style=style, pve=STYLE_PVE.get(style, True), edits=())
        if self.editor is not None:
            self.editor.restart(style_settings(style), map_id(self.draft.map_name))
        if style == "custom" and not self.adjust.expanded:
            self.adjust.set_expanded(True)
        self.adjust.set_summary(f"Every setting, starting from {style_words(style)}")

    def build_who_step(self):
        step = QWidget()
        box = QVBoxLayout(step)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(14)
        # One group across the three cards: each radio sits in its own card, so Qt's automatic exclusivity
        # (siblings only) never tied them together and two could be on at once (build13, András).
        self.who_group = QButtonGroup(step)
        self.who_group.setExclusive(True)

        def option(title, words):
            frame = PickFrame()
            frame.setObjectName("card")
            inner = QVBoxLayout(frame)
            inner.setContentsMargins(22, 18, 22, 18)
            inner.setSpacing(6)
            choice = QRadioButton(title)
            choice.setProperty("role", "row-title")
            choice.setAccessibleName(title)
            choice.setCursor(Qt.CursorShape.PointingHandCursor)
            inner.addWidget(choice)
            self.who_group.addButton(choice)
            frame.choice = choice   # a click anywhere on the card picks it
            text = label(words, "small", wrap=True)
            text.setContentsMargins(26, 0, 0, 0)
            inner.addWidget(text)
            box.addWidget(frame)
            return choice, inner, text

        self.solo_card, _inner, _text = option(*SOLO_CHOICE)
        self.solo_card.toggled.connect(lambda on: on and self.change(who="solo"))
        self.friends_card, inner, _text = option(*FRIENDS_CHOICE)
        self.friend_details = QWidget()
        details = QVBoxLayout(self.friend_details)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(6)
        inner.addWidget(self.friend_details)
        inner = details
        self.friend_hint = label(PICK_FRIENDS, "small", wrap=True)
        self.friend_hint.setContentsMargins(26, 6, 0, 0)
        inner.addWidget(self.friend_hint)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search friends")
        self.search.setAccessibleName("Search friends")
        self.search.textChanged.connect(self.filter_friends)
        inner.addWidget(self.search)
        people = QWidget()
        self.friend_list = QVBoxLayout(people)
        self.friend_list.setContentsMargins(26, 0, 8, 0)
        self.friend_list.setSpacing(2)
        self.friend_scroll = QScrollArea()
        self.friend_scroll.setWidgetResizable(True)
        self.friend_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.friend_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.friend_scroll.setWidget(people)
        people.setAutoFillBackground(False)
        self.friend_scroll.viewport().setAutoFillBackground(False)
        inner.addWidget(self.friend_scroll)
        self.friend_boxes = {}
        self.friends_card.setChecked(True)
        self.friends_card.toggled.connect(lambda on: on and self.change(who="friends"))

        self.crew_card, inner, self.crew_words = option(CREW_CHOICE, "")
        self.crew_details = QWidget()
        details = QVBoxLayout(self.crew_details)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(6)
        inner.addWidget(self.crew_details)
        inner = details
        self.crew_pick = QComboBox()
        self.crew_pick.setAccessibleName("Crew")
        self.crew_pick.currentIndexChanged.connect(self.crew_changed)
        inner.addWidget(self.crew_pick, 0, Qt.AlignmentFlag.AlignLeft)
        self.crew_name = QLineEdit()
        self.crew_name.setPlaceholderText("Crew name")
        self.crew_name.setAccessibleName("Crew name")
        self.crew_name.setMaxLength(40)
        self.crew_name.textChanged.connect(lambda text: self.change(crew_name=text))
        inner.addWidget(self.crew_name)
        self.crew_card.toggled.connect(lambda on: on and self.change(who="crew"))

        self.offline = QFrame()
        self.offline.setObjectName("card")
        offline = QHBoxLayout(self.offline)
        offline.setContentsMargins(16, 12, 16, 12)
        offline.addWidget(label(OFFLINE_TEXT, "small", wrap=True), 1)
        self.go_online = button("Go online", self.come_online, "secondary")
        offline.addWidget(self.go_online)
        self.offline.hide()
        box.addWidget(self.offline)
        box.addStretch()
        return step

    # Filling in
    def change(self, **values):
        self.draft = replace(self.draft, **values)
        if "who" in values and hasattr(self, "crew_details"):
            # Only the chosen card shows its own controls (friends to pick, a crew), so nothing else looks set.
            self.friend_details.setVisible(self.draft.who == "friends")
            self.crew_details.setVisible(self.draft.who == "crew")
        if not hasattr(self, "preview"):
            return   # still being built
        self.update_preview()
        self.check()

    def name_changed(self, text):
        self.counter.setText(f"{len(text)} / {NAME_LIMIT}")
        show_if(self.counter, len(text) >= COUNTER_FROM)
        self.change(name=text)

    def pick_map(self, name):
        self.paid_note.setVisible(self.tiles[name].chip == "Paid expansion")
        self.change(map_name=name)
        if getattr(self, "editor", None) is not None:   # Ragnarok-only settings come and go, edits stay
            self.editor.map_id = map_id(name)
            self.editor.show_list()

    def toggle_friend(self, user_id, on):
        chosen = [friend for friend in self.draft.friends if friend != user_id]
        if on:
            chosen.append(user_id)
        self.change(friends=tuple(chosen))
        full = len(self.draft.friends) >= FRIENDS_LIMIT
        for other, box in self.friend_boxes.items():
            box.setEnabled(box.isChecked() or not full)

    def filter_friends(self, text):
        needle = text.strip().casefold()
        for box in self.friend_boxes.values():
            box.setVisible(not needle or needle in box.text().casefold())

    def crew_changed(self, index):
        crew_id = self.crew_pick.itemData(index) or ""
        self.change(crew_id=crew_id)

    def update_preview(self):
        crews = crews_of(self.ctx)
        self.preview.show_draft(self.draft, crews)
        crew = who_words(replace(self.draft, who="crew"), crews) if crews or self.draft.crew_name else "your crew"
        self.crew_words.setText(CREW_TEXT.format(crew=crew))

    def taken_names(self):
        view = self.worlds_view()
        web = getattr(view, "web", None)
        names = [world.get("name") or "" for world in getattr(web, "worlds", ()) or ()
                 if world.get("role") in ("owner", None)]
        return names

    def worlds_view(self):
        window = getattr(self.ctx, "window", None)
        views = getattr(window, "views", None)
        return views[WORLDS] if views else None

    def problem_now(self):
        """What keeps Continue (or Create world) greyed, or ""."""
        if self.step == 0:
            return name_problem(self.draft.name, self.taken_names())
        if self.step == 2:
            if appears_offline(self.ctx):
                return " "   # the offline card says it
            if self.draft.who == "crew" and not self.draft.crew_id and not clean_name(self.draft.crew_name):
                return "Give your crew a name."
        return ""

    def check(self):
        if self.creating:
            return
        problem = self.problem_now()
        self.next_button.setEnabled(not problem)
        typed = self.step != 0 or bool(self.draft.name)
        self.problem.setText(problem.strip())
        show_if(self.problem, bool(problem.strip()) and typed)
        self.offline.setVisible(self.step == 2 and appears_offline(self.ctx))

    # Moving
    def show_step(self, index):
        self.step = index
        self.pages.setCurrentIndex(index)   # the card is as tall as this step: the others are hidden
        self.step_title.setText(STEPS[index])
        self.dots.set(index)
        self.back_button.setText("Cancel" if index == 0 else "Back")
        last = index == len(STEPS) - 1
        self.next_button.setText("Create world" if last else "Continue")
        from ..components import icon
        from PySide6.QtGui import QIcon
        self.next_button.setIcon(QIcon() if last else icon("Chevron", "text", 16))
        if index == 2:
            self.fill_people()
        self.update_preview()
        self.check()
        if index == 0:
            self.name_field.setFocus()

    def go_on(self):
        if self.creating or self.problem_now():
            return
        if self.step < len(STEPS) - 1:
            self.show_step(self.step + 1)
        else:
            self.create()

    def go_back(self):
        if self.creating:
            return
        if self.step == 0:
            self.close_flow()
        else:
            self.show_step(self.step - 1)

    def close_flow(self):
        """Cancel, Esc or ‹ Worlds: straight back when nothing was filled in, else Discard this new world?"""
        if self.creating:
            return
        if self.draft.touched():
            dialog = Dialog(self.window(), "Discard this new world?", "", confirm="Discard",
                            cancel="Keep editing", destructive=True)
            if dialog.exec() != Dialog.DialogCode.Accepted:
                return
        self.reset()
        self.ctx.open_view(WORLDS)

    def keyPressEvent(self, event):   # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close_flow()
            return
        super().keyPressEvent(event)

    def reset(self):
        self.draft = Draft()
        self.name_field.clear()
        self.tiles["The Island"].setChecked(True)
        self.styles["defaults"].setChecked(True)
        if self.editor is not None:
            self.editor.restart({}, map_id("The Island"))
        if self.adjust.expanded:
            self.adjust.set_expanded(False, animate=False)
        self.mod_picker.set_mods(())
        if self.mods_card.expanded:
            self.mods_card.set_expanded(False, animate=False)
        self.pve.setChecked(True)
        self.family.setChecked(True)
        self.friends_card.setChecked(True)
        self.crew_name.clear()
        self.draft = Draft()
        self.show_step(0)

    def start(self):
        """From New world: a draft left half done is continued, else a fresh one."""
        if not self.creating:
            self.show_step(0 if not self.draft.touched() else self.step)

    def refresh(self):
        self.check()

    def fill_people(self):
        while self.friend_list.count():
            item = self.friend_list.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.friend_boxes = {}
        friends = friends_of(self.ctx)
        from .friends import status_text
        for person in sorted(friends, key=lambda p: p.label.casefold()):
            row = QHBoxLayout()
            box = QCheckBox(person.label)
            box.setChecked(person.user_id in self.draft.friends)
            box.toggled.connect(lambda on, uid=person.user_id: self.toggle_friend(uid, on))
            line = QWidget()
            line_box = QHBoxLayout(line)
            line_box.setContentsMargins(0, 4, 0, 4)
            line_box.addWidget(box, 1)
            line_box.addWidget(label(status_text(person), "small"))
            self.friend_list.addWidget(line)
            self.friend_boxes[person.user_id] = box
            del row
        self.friend_hint.setText(PICK_FRIENDS if friends else NO_FRIENDS)
        self.friend_scroll.setFixedHeight(min(300, 44 * len(friends) + 4))   # past about seven rows it scrolls
        self.friend_scroll.setVisible(bool(friends))
        self.search.setVisible(len(friends) > SEARCH_FROM)
        crews = crews_of(self.ctx)
        self.crew_pick.blockSignals(True)
        self.crew_pick.clear()
        for crew in crews:
            self.crew_pick.addItem(crew.name, crew.crew_id)
        chosen = next((i for i, crew in enumerate(crews) if crew.crew_id == self.draft.crew_id), 0)
        self.crew_pick.setCurrentIndex(chosen if crews else -1)
        self.crew_pick.blockSignals(False)
        self.crew_pick.setVisible(bool(crews))
        self.crew_pick.setEnabled(len(crews) > 1)
        self.crew_name.setVisible(not crews)
        if crews and not self.draft.crew_id:
            self.draft = replace(self.draft, crew_id=crews[chosen].crew_id)

    def come_online(self):
        window = getattr(self.ctx, "window", None)
        change = getattr(window, "change_appear_offline", None)
        if callable(change):
            change(False)
        QTimer.singleShot(1500, self, self.check)

    # Creating
    def social(self):
        return getattr(self.ctx, "social", None)

    def lock(self, on):
        self.creating = on
        self.form.setEnabled(not on)
        self.back_link.setEnabled(not on)
        if on:
            self.next_button.setText("Creating…")
            self.still.start(STILL_WORKING_MS)
        else:
            self.still.stop()
            self.show_step(self.step)

    def fail(self, error):
        self.lock(False)
        self.problem.setText(error or "The world wasn’t created. Try again.")
        self.problem.show()

    def create(self):
        social = self.social()
        if social is None or not hasattr(social, "call"):
            self.fail("Sign in to Sharever to create a world.")
            return
        self.lock(True)
        draft = self.draft
        if draft.who == "crew" and not draft.crew_id:
            def made(reply, error, _code=None):
                crew_id = reply.get("crewId") if isinstance(reply, dict) else None
                if error or not crew_id:
                    self.fail(f"The crew wasn’t created, so the world wasn’t either. {error or ''}".strip())
                    return
                self.draft = replace(self.draft, crew_id=crew_id, crew_name="")
                self.send_create(crew_id)

            if not social.call("crews/create", {"name": clean_name(draft.crew_name)}, made, "create your crew"):
                self.fail("")
            return
        self.send_create(draft.crew_id if draft.who == "crew" else None)

    def send_create(self, crew_id, retried=False):
        body = request_body(self.draft, crew_id)
        token = object()
        self.attempt = token

        def created(reply, error, code=None):
            if self.attempt is not token:
                return   # given up on: the list was read instead
            self.attempt = None
            world_id = reply.get("worldId") if isinstance(reply, dict) else None
            if error or not world_id:
                self.fail(f"{error} ({code})" if error and code else error)
                return
            self.done(world_id)

        def no_answer():
            if self.attempt is not token:
                return
            self.attempt = None
            self.find_or_retry(body["name"], crew_id, retried)

        if not self.social().call("worlds/create", body, created, "create this world"):
            self.fail("")
            return
        QTimer.singleShot(ANSWER_WAIT_MS, self, no_answer)

    def find_or_retry(self, name, crew_id, retried):
        """No answer: read the list first. There already: carry on. Not there: try once more."""
        before = {str(world.get("worldId") or "").lower() for world in self.known_worlds()}

        def listed(reply, error, _code=None):
            worlds = [w for w in (reply or {}).get("worlds") or [] if isinstance(w, dict)] if not error else None
            if worlds is None:
                self.fail("Connect couldn’t tell whether the world was created. Look in Worlds before trying again.")
                return
            new = [w for w in worlds if clean_name(w.get("name")) == name and w.get("role") in ("owner", None)
                   and str(w.get("worldId") or "").lower() not in before]
            if new:
                self.done(new[0].get("worldId"))
            elif retried:
                self.fail("sharever.app didn’t answer. Try again in a moment.")
            else:
                self.send_create(crew_id, retried=True)

        self.social().call("worlds/list", {}, listed, "load your worlds")

    def known_worlds(self):
        web = getattr(self.worlds_view(), "web", None)
        return list(getattr(web, "worlds", ()) or ())

    def done(self, world_id):
        friends = tuple(self.draft.friends) if self.draft.who == "friends" else ()
        name = clean_name(self.draft.name)
        social = self.social()
        if friends and hasattr(social, "invite"):
            def invited(count, error):
                if error:
                    missed = len(friends) - (count or 0)
                    self.ctx.toast(f"{missed} invite{'s' if missed != 1 else ''} couldn’t be sent",
                                   "Try again from the world’s People tab.", "warning")

            try:
                social.invite(world_id, friends, invited)
            except Exception:   # noqa: BLE001 - the world is made; invites can be sent again
                log.exception("Invites after creating a world")
        self.creating = False
        self.still.stop()
        self.draft = Draft()
        self.reset()
        self.ctx.toast("World created", name, "success")
        self.open_created(world_id)

    def open_created(self, world_id):
        """The new world's page, once the list has it; Worlds until then."""
        view = self.worlds_view()
        web = getattr(view, "web", None)
        self.ctx.open_view(WORLDS)
        if view is None or web is None:
            return
        wanted = str(world_id).lower()
        page = getattr(getattr(self.ctx, "window", None), "views", [None] * 3)[2]
        if page is not None:
            page.created = wanted

        def look():
            match = next((w for w in getattr(web, "worlds", ()) if str(w.get("worldId") or "").lower() == wanted),
                         None)
            if match is None:
                return False
            try:
                web.changed.disconnect(look)
            except (RuntimeError, TypeError):
                pass
            QTimer.singleShot(0, self, lambda: view.select(("web", match.get("worldId"))))
            return True

        if not look() and hasattr(web, "changed"):
            web.changed.connect(look)
            if hasattr(web, "load"):
                web.load()
