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
from types import SimpleNamespace

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout,
                               QLineEdit, QRadioButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ..ark_catalog import NEW_WORLD
from ..components import Dialog, SettingRow, Toggle, button, card, icon_pixmap, label, show_if
from ..pages import header, page
from ..social_qt import PARITY_ERRORS
from .common import WORLDS
from ..painting import ends_painters

log = logging.getLogger(__name__)

NAME_LIMIT = 60
COUNTER_FROM = 50
FRIENDS_LIMIT = 20
WORLDS_LIMIT = 50
ANSWER_WAIT_MS = 20_000     # no answer by then: read the list before trying again
STILL_WORKING_MS = 10_000
SEARCH_FROM = 8             # more friends than this: a search field over the list

STEPS = ("Name and map", "How it plays", "Who plays")
PAID_NOTE = "Everyone who joins needs to own this map."
MAP_NOTE = "You can’t change the map after the first start."
NAME_MISSING = "Give your world a name."
# build13 (the owner): three ways to play. Each is only a starting point: Adjust settings opens every setting.
STYLES = (("defaults", "Game defaults", "ARK as it comes. Nothing changed.", "Worlds", "1× experience, taming and harvest"),
          ("pvp1000", "1000x PvP", "Everything 1000× faster, PvP on, wild dinos up to level 300.", "Rocket",
           "1000× experience, taming and harvest"),
          ("custom", "Custom", "Start from the defaults and set everything yourself.", "gear", "Every setting open, from the start"))
STYLE_PVE = {"defaults": True, "pvp1000": False, "custom": True}   # where PvE starts for each
ADJUST_TITLE = "Adjust settings"
PVE_TEXT = "Players can’t hurt each other’s dinos or buildings. Turn off for PvP."
FAMILY_TEXT = "Friends playing through Steam Family Sharing can join."
LATER_TEXT = ""   # build13: back once world editing lands
# build13 (the owner): three choices, one at a time. Only the crew gets the save.
SOLO_CHOICE = ("Only me", "Just you. Nobody else can see or join. Runs on your PC.")
FRIENDS_CHOICE = ("Me and friends I invite",
                  "Friends you invite can join. It runs on your PC and the save stays with you.")
PRIVACY = {"solo": "private", "friends": "invite", "crew": "crew"}
CREW_CHOICE = "My crew"
CREW_TEXT = "Everyone in {crew} can play. Any crew PC can host and carry on from the newest save."
PICK_FRIENDS = "Pick friends now."
NO_FRIENDS = "No friends yet."
OFFLINE_TEXT = "You’re set to appear offline, and an offline PC can’t host. Go online to create this world."
ALREADY_CREATING = "A world is already being created. Wait for it to finish."
PREVIEW_NOTE = "This is how it looks in Worlds, for you and everyone you pick."
PC_PROFILES = "Profiles on this PC"
USE_LISTS_WORDS = "Use one of my lists"
ADD_MODS_FIRST = "Add mods to change their settings"
RESET_DEFAULT = "Reset to game default"
RESET_ALL_MODS = "Reset all mod settings to game default"
START_OVER = "Start over"
CREATED_LINE = "World created. One more step, then you can play."
FULL_TEXT = "You’ve hit 50 worlds, the most an account can have. Delete one to make room."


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
    # From an imported profile (plan M1): INI lines the server stores only once it can (server_features).
    resources: tuple = ()         # HarvestResourceItemAmountClassMultipliers rows, as text
    sections: tuple = ()          # ((mod section, ((key, text), ...)), ...)
    other: tuple = ()             # ((file, section, key, text), ...)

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


def draft_settings(draft):
    """(typed settings, {key: why left out}) for a draft: what worlds/create sends and what it can't."""
    settings = dict(NEW_WORLD)
    settings.update({"serverPVE": bool(draft.pve), "AllowSharedConnections": bool(draft.family),
                     "EnablePvPGamma": True, "DisablePvEGamma": False, "ShowFloatingDamageText": True})
    settings.update(style_settings(draft.style))
    settings.update(dict(draft.edits))
    from ..ark_catalog import typed_settings
    return typed_settings(settings)   # typed as the site wants them (build13: a 400 on "True")


def left_out_words(problems):
    """The warning when settings couldn't be sent (20 Dec review: they were dropped without a word), or ""."""
    if not problems:
        return ""
    names = sorted(str(key) for key in problems)
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    count = f"{len(names)} setting" + ("" if len(names) == 1 else "s")
    return f"{count} weren’t saved because Sharever doesn’t know them yet: {shown}." if len(names) > 1 else \
        f"{count} wasn’t saved because Sharever doesn’t know it yet: {shown}."


def draft_profile(draft):
    """The draft as an ark_profiles.Profile: what a review compares with, and what Save as a profile keeps."""
    from ..ark_catalog import catalog
    from ..ark_profiles import Profile
    settings = []
    known = catalog().settings
    values = dict(style_settings(draft.style))
    values.update({"serverPVE": draft.pve, "AllowSharedConnections": draft.family})
    values.update(dict(draft.edits))
    for key, value in values.items():
        if key in known:
            settings.append((key, ("True" if value else "False") if isinstance(value, bool) else
                             (f"{value:g}" if isinstance(value, float) else str(value))))
    return Profile(kind="world", name=clean_name(draft.name), map_id=map_id(draft.map_name),
                   settings=tuple(settings), mods=tuple(draft.mods), resources=draft.resources,
                   sections=draft.sections, other=draft.other)


def draft_from_profile(draft, profile):
    """``draft`` taking ``profile``: its map, mods, settings (as edits over the chosen preset) and INI lines."""
    from ..ark_catalog import catalog, typed_value
    from ..ark_worlds import MAPS
    known = catalog().settings
    edits = dict(draft.edits)
    pve, family = draft.pve, draft.family
    base = style_settings(draft.style)
    for key, text in profile.settings:
        try:
            value = typed_value(known[key], text)
        except (KeyError, ValueError):
            continue
        if key == "serverPVE":
            pve = bool(value)
        elif key == "AllowSharedConnections":
            family = bool(value)
        elif base.get(key) == value:
            edits.pop(key, None)
        else:
            edits[key] = value
    map_name = MAPS[profile.map_id][0] if profile.map_id in MAPS else draft.map_name
    return replace(draft, map_name=map_name, pve=pve, family=family, edits=tuple(sorted(edits.items())),
                   mods=tuple(profile.mods), resources=tuple(profile.resources), sections=tuple(profile.sections),
                   other=tuple(profile.other))


def world_sections(draft):
    """The mod sections the new world gets. A mod Connect has a settings form for brings its section only while
    that mod is among the world's mods (build22: an import's 21 mod values stayed counted, and would have been
    sent, with no mod chosen). A section Connect knows no mod for stays: it can't be told whose it is."""
    from ..ark_profiles import mod_infos
    infos = mod_infos()
    have = {mod_id for mod_id, _title, _on in draft.mods}
    return tuple((name, pairs) for name, pairs in draft.sections
                 if infos.get(name.casefold()) is None or infos[name.casefold()].workshop_id in have)


def parked_sections(draft):
    """The mod sections kept in the draft for mods that aren't in the world: not counted and not sent. They
    come to life when their mod is added, and Reset or Start over clears them."""
    live = {name for name, _pairs in world_sections(draft)}
    return tuple((name, pairs) for name, pairs in draft.sections if name not in live)


def without_mods_sections(draft, mod_ids):
    """``draft`` without the sections of the mods ``mod_ids`` (a mod taken out takes its settings along)."""
    from ..ark_profiles import mod_infos
    infos = mod_infos()
    gone = {str(mod_id) for mod_id in mod_ids}
    return replace(draft, sections=tuple(
        (name, pairs) for name, pairs in draft.sections
        if infos.get(name.casefold()) is None or infos[name.casefold()].workshop_id not in gone))


def brought(draft):
    """What an import, a profile or the player's own edits put on How it plays beyond the game's defaults:
    {"settings", "mod settings", "resource rows", "extra lines": count}, only the ones above zero."""
    from ..ark_profiles import mod_infos
    infos = mod_infos()
    counts = {"settings": len(draft.edits),
              "mod settings": sum(len(pairs) for name, pairs in draft.sections if name.casefold() in infos),
              "resource rows": len(draft.resources),
              "extra lines": len(draft.other) + sum(len(pairs) for name, pairs in draft.sections
                                                    if name.casefold() not in infos)}
    return {what: count for what, count in counts.items() if count}


def started_over(draft):
    """``draft`` with How it plays back at the game's defaults: Game defaults, PvE and Family Sharing as a new
    world has them, no changed setting, no mod settings, no resource rows and no extra lines. The name, the map,
    the mods and who plays stay."""
    return replace(draft, style="defaults", pve=STYLE_PVE["defaults"], family=True, edits=(), resources=(),
                   sections=(), other=())


def request_body(draft, crew_id=None):
    """The worlds/create body: everything in one call, with this PC as the host. Settings it can't send are
    left out here; draft_settings says which, and the World created message names them."""
    settings, _left_out = draft_settings(draft)
    body = {"name": clean_name(draft.name), "mapId": map_id(draft.map_name),
            "privacy": PRIVACY.get(draft.who, "invite"), "preset": "custom",   # the site's word for "values sent"
            "settings": settings, "hostThisDevice": True}
    if draft.mods:
        # Always with a label (the site refuses a mod without one): the name, else "Workshop mod <id>".
        from ..parity import mod_entry
        body["mods"] = [mod_entry(mod_id, clean_name(title), on) for mod_id, title, on in draft.mods]
    if draft.who == "crew" and crew_id:
        body["crewId"] = crew_id
    sections = world_sections(draft)   # never a mod's settings without the mod
    if draft.resources or sections or draft.other:
        # Only sent once Sharever's server can store them: SocialModel strips these fields until then.
        from ..ark_profiles import overrides
        gus, game = overrides(replace(draft_profile(draft), sections=sections))
        if gus:
            body["iniOverrides"] = gus
        if game:
            body["gameIniOverrides"] = game
    return body


def mods_words(mods):
    used = sum(1 for _id, _title, on in mods if on)
    if not mods:
        return "None yet. Paste a Workshop ID or link"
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

    @ends_painters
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

    @ends_painters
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

    @ends_painters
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
        # Review import (boards P05, P08, P09): a page of the flow, shown in place of How it plays.
        self.review_page = QWidget()
        self.review_box = QVBoxLayout(self.review_page)
        self.review_box.setContentsMargins(0, 0, 0, 0)
        self.pages.addWidget(self.review_page)
        self.reviewing = None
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
            choice.clicked.connect(lambda _checked=False, k=key: self.style_clicked(k))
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
        # Steam Workshop mods, in load order (build13, the owner: "adding mods wasn't in the flow").
        from .mod_picker import ModPicker
        from .mod_picker import ListSource
        try:
            source = ListSource(self.ctx, library=lambda: self.library())
        except Exception:   # noqa: BLE001  no lists then: search and paste still work
            source = None
        self.list_source = source
        self.mod_picker = ModPicker(lists=source, mod_settings=True, details=self.open_mod_details,
                                    details_under=True)
        self.mod_picker.list_used.connect(self.list_picked)
        self.mod_picker.profile_used.connect(self.pc_profile_picked)
        self.mod_picker.settings_asked.connect(self.configure_mod_id)
        self.mod_picker.changed.connect(lambda mods: (self.change(mods=mods),
                                                      self.mods_card.set_summary(mods_words(mods))))
        self.mods_card = FoldCard("puzzle", "Mods", mods_words(()), rows=[self.mod_picker])
        box.addWidget(self.mods_card)
        box.addWidget(self.build_profile_row())
        if source is not None:
            source.changed.connect(self.show_profiles_button)
        # Mod settings from an imported profile (plan M1): one Configure per described mod.
        self.mod_settings_body = QWidget()
        self.mod_settings_box = QVBoxLayout(self.mod_settings_body)
        self.mod_settings_box.setContentsMargins(0, 4, 0, 0)
        self.mod_settings_card = FoldCard("puzzle", "Mod settings", "", rows=[self.mod_settings_body])
        self.mod_settings_card.hide()
        box.addWidget(self.mod_settings_card)
        step.setAcceptDrops(True)
        step.dragEnterEvent = self.drag_enter
        step.dropEvent = self.drop_files
        if LATER_TEXT:
            box.addWidget(label(LATER_TEXT, "small", wrap=True))
        box.addStretch()
        return step

    # Profiles (plan M1) -------------------------------------------------------------------------
    def build_profile_row(self):
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        # The three buttons go under the words when the row is short: beside them the words were cut to "Start
        # from another se" at 1280x800 (23 Dec)
        from ..components import SpillRow
        title = label("Start from another server", "row-title")
        row = SpillRow(spacing=8, room=lambda: title.sizeHint().width())
        row.set_words(title)
        self.import_button = button("Import settings…", self.import_file, "secondary", "Upload")
        self.paste_button = button("Paste", self.paste_settings, "secondary", "Copy")
        # build26: lists and profiles are picked in the Mods card ("Use one of my lists"), those in the account
        # and those on this PC together. This button only manages the files on this PC (export, share, delete),
        # so it is there only when there are any: never an empty "My profiles" again.
        self.profiles_button = button(PC_PROFILES, self.open_library, "secondary", "Save")
        self.profiles_button.hide()
        for control in (self.import_button, self.paste_button, self.profiles_button):
            row.addWidget(control)
        column.addLayout(row)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.drop_line = label("Have settings from another server? Drop the ZIP or the INI files anywhere on this "
                               "step.", "small", wrap=True)
        tools.addWidget(self.drop_line, 1)
        self.save_profile_button = button("Save as a profile…", self.save_profile, "link")
        self.view_ini_button = button("View as INI", self.view_ini, "link")
        tools.addWidget(self.save_profile_button)
        tools.addWidget(self.view_ini_button)
        column.addLayout(tools)
        self.held_line = label("", "small", wrap=True)
        self.held_line.hide()
        column.addWidget(self.held_line)
        # Start over (build26): everything an import or a profile brought to this step, said in numbers, and
        # one button that puts the step back to the game's defaults.
        over = QHBoxLayout()
        over.setSpacing(10)
        self.brought_line = label("", "small", wrap=True)
        over.addWidget(self.brought_line, 1)
        self.start_over_button = button(START_OVER, self.start_over, "secondary", "Refresh")
        self.start_over_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.start_over_button.setAccessibleName("Start over: this step back to game defaults")
        over.addWidget(self.start_over_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.start_over_row = QWidget()
        self.start_over_row.setLayout(over)
        over.setContentsMargins(0, 0, 0, 0)
        self.start_over_row.hide()
        column.addWidget(self.start_over_row)
        return holder

    def show_profiles_button(self):
        source = getattr(self, "list_source", None)
        has = bool(source is not None and source.local)
        if self.profiles_button.isHidden() == has:
            self.profiles_button.setVisible(has)

    def list_picked(self, found):
        """A list from "Use one of my lists": its mods are in already (the picker's); a world or settings
        profile's settings and map go into the draft here, by the same path an import takes."""
        settings = getattr(found, "settings", None)
        if found.kind == "mods" or settings is None:
            return   # a mod list: the mods changed, the settings stay as they are
        from ..ark_profiles import GAME, GUS, ImportProblem, Profile, merge, read_ini
        from ..ark_worlds import MAPS
        profile = Profile(kind=found.kind)
        for file_name, text in ((GUS, settings.ini), (GAME, settings.game_ini)):
            if (text or "").strip():
                try:
                    profile = merge(profile, replace(read_ini(text, file_name=file_name), mods=()))
                except ImportProblem:
                    continue
        map_now = settings.map_id if found.kind == "world" and settings.map_id in MAPS else ""
        self.take_settings(replace(profile, mods=tuple(self.draft.mods), map_id=map_now), found.name,
                           self.mod_picker.settings_was)

    def take_settings(self, profile, name, source=None):
        """A settings or world profile's settings in place of the ones here (never on top of them: what an
        earlier profile set and this one doesn't goes back to the play style's value). The mods are the caller's:
        the draft's own for a settings profile, the profile's for a world profile."""
        before = self.draft
        source = self.mod_picker.settings_from if source is None else source
        self.draft = replace(self.draft, edits=(), resources=(), sections=(), other=())
        if self.take_profile(profile) is False:
            self.draft = before
            self.mod_picker.set_settings_source(source)
            return False
        self.undo_draft = before
        self.mod_picker.set_settings_source(name)
        if self.quick is not None:
            return True   # the short sheet said where the settings come from; nothing to undo there
        self.ctx.toast("Settings changed", f"This world uses the settings from {name}.", "success",
                       ("Undo", lambda d=before, s=source: self.undo_to(d, s)))
        return True

    def pc_profile_picked(self, profile):
        """A profile saved on this PC, from "Use one of my lists": a mod list gives its mods and leaves the
        settings, a settings profile gives its settings and leaves the mods, a world profile gives both."""
        name = profile.name or "a profile on this PC"
        if profile.kind == "mods":
            before = self.draft
            self.draft = replace(self.draft, mods=tuple(profile.mods))
            self.sync_controls()
            self.mod_picker.set_mods_source(name)
            self.ctx.toast("Mods changed", f"This world uses the mods from {name}.", "success",
                           ("Undo", lambda d=before: self.undo_to(d)))
            return True
        if profile.kind == "settings":
            return self.take_settings(replace(profile, mods=tuple(self.draft.mods), map_id=""), name)
        taken = self.take_settings(profile, name)
        if taken:
            self.mod_picker.set_mods_source(name)
        return taken

    def open_mod_details(self, mod_id, title=""):
        """A mod row's Details (its button, or a click on the row): the mod's details sheet over this page."""
        from ..mods_api import workshop_id
        from ..workshop_search import WorkshopItem
        from .mod_sheet import open_for
        if workshop_id(mod_id) is None:   # it becomes part of a file name and a web address
            return None
        return open_for(self, WorkshopItem(mod_id, title or ""), self.ctx)

    def configure_mod_id(self, mod_id):
        from ..ark_profiles import mod_infos
        info = next((info for info in mod_infos().values() if info.workshop_id == mod_id), None)
        if info is not None:
            return self.configure_mod(info)
        # No form for this mod yet: the sheet that asks for one, the mod already filled in
        from ..mods_api import ModEntry
        from .mods_list_settings import Asker, request_settings
        title = next((title for number, title, _on in self.draft.mods if number == mod_id), "")
        return request_settings(Asker(self, self.ctx), ModEntry(str(mod_id), title or ""))

    quick = None    # (done(world id), failed(words)) while the short sheet (quick_world) is creating
    quick_problem = ""
    quick_kept = None   # the half-done New world the short sheet's create took the place of (keep_draft)

    def start_from_list(self, full, name=None, map_name=None, who=None, crew_id="", follow=None):
        """New world with this list (Mods, Use in a world): the list applied and linked, then Name and map.
        ``name``, ``map_name``, ``who``, ``crew_id`` and ``follow``: what the short sheet had filled in (More
        options)."""
        if self.creating:
            return False
        self.mod_picker.use_list(full)
        self.mod_picker.set_follow(follow)
        self.prefill(name, map_name, who, crew_id)
        self.open_at_start()
        return True

    def prefill(self, name=None, map_name=None, who=None, crew_id=""):
        """The flow's own controls set as the short sheet had them, so the draft and the screen agree."""
        if name is not None:
            self.name_field.setText(clean_name(name)[:NAME_LIMIT])
        if map_name in self.tiles and not self.tiles[map_name].isChecked():
            self.tiles[map_name].setChecked(True)
        choice = {"solo": self.solo_card, "friends": self.friends_card, "crew": self.crew_card}.get(who)
        if choice is not None:
            choice.setChecked(True)
            self.change(who=who, crew_id=crew_id if who == "crew" else self.draft.crew_id)

    def quick_create(self, full, name, map_name, who, crew_id, done, failed, follow=None):
        """The short sheet's Create: a fresh draft with the list or profile in (its mods, settings and map),
        the sheet's name, map and who plays, then the same create as the full flow: the same request_body, the
        same link to the list (``follow``: the sheet's Follow updates), the same answers. ``done(world id)`` or
        ``failed(words)`` always tell the sheet, also when nothing was sent. A New world left half done is put
        back afterwards, whether the world was made or not (keep_draft)."""
        if self.creating:
            failed(ALREADY_CREATING)   # the create on its way keeps its own answers
            return False
        self.quick, self.quick_problem, self.quick_kept = (done, failed), "", self.keep_draft()
        try:
            self.reset()
            self.mod_picker.use_list(full)
            self.mod_picker.set_follow(follow)
            self.prefill(name, map_name, who, crew_id)
        except Exception:
            self.quick = None
            self.restore_kept()
            raise
        problem = self.quick_problem or name_problem(self.draft.name, self.taken_names())
        if not problem and appears_offline(self.ctx):
            problem = OFFLINE_TEXT
        if not problem and self.draft.who == "crew" and not self.draft.crew_id:
            problem = "Pick a crew."
        if problem:
            self.quick = None
            self.restore_kept()
            failed(problem)
            return False
        self.create()
        return True

    def keep_draft(self):
        """A New world left half done, to put back after the short sheet's create: the draft, its step, where
        its mods and settings came from and what was open. None when nothing was filled in."""
        if not self.draft.touched():
            return None
        picker = self.mod_picker
        linked = picker.list_row is not None
        return SimpleNamespace(
            draft=self.draft, step=self.step, undo=getattr(self, "undo_draft", None),
            from_list=picker.from_list, mods_from=picker.mods_from, settings_from=picker.settings_from,
            settings_was=picker.settings_was, follow=picker.follow.isChecked() if linked else None,
            follow_line=picker.follow_line.text() if linked else "",
            mods_open=self.mods_card.expanded, adjust_open=self.adjust.expanded)

    def put_back(self, kept):
        """The half-done New world of ``keep_draft`` again, on a fresh form: every control shown from it."""
        draft, picker = kept.draft, self.mod_picker
        self.reset()
        self.name_field.setText(draft.name)
        self.crew_name.setText(draft.crew_name)
        choice = {"solo": self.solo_card, "friends": self.friends_card, "crew": self.crew_card}.get(draft.who)
        if choice is not None:
            choice.setChecked(True)
        self.draft = draft            # the controls' own handlers wrote parts of it; this is all of it
        self.sync_controls()          # play style, PvE, Family Sharing, mods, map, every setting, mod settings
        picker.from_list, picker.mods_from = kept.from_list, kept.mods_from
        picker.settings_from, picker.settings_was = kept.settings_from, kept.settings_was
        if kept.follow is not None and picker.list_row is not None:
            picker.follow.setChecked(kept.follow)
            picker.follow_line.setText(kept.follow_line)
        picker.show_link()
        self.draft = draft
        self.fill_people()            # the friends ticked and the crew picked
        if kept.undo is not None:
            self.undo_draft = kept.undo
        for card_, was_open in ((self.mods_card, kept.mods_open), (self.adjust, kept.adjust_open)):
            if card_.expanded != was_open:
                card_.set_expanded(was_open, animate=False)
        self.step = kept.step         # no slide: the page isn't the one being looked at
        self.show_step(kept.step)

    def restore_kept(self):
        """After the short sheet's create, made or not: the New world that was half done is there again."""
        kept, self.quick_kept = self.quick_kept, None
        if kept is None:
            return False
        try:
            self.put_back(kept)
        except Exception:   # noqa: BLE001 - the create's own answer still reaches the sheet
            log.exception("Putting an unfinished New world back")
            return False
        return True

    def start_from_profile(self, profile):
        """New world with an import (Mods, Import, "Create a world with this"): the whole import in the draft,
        by the path Import settings takes. False when the host would refuse it (said in a dialog)."""
        if self.creating:
            return False
        self.mod_picker.forget_list()
        if self.take_profile(profile) is False:
            return False
        self.open_at_start()
        return True

    def open_at_start(self):
        if self.reviewing is not None:
            self.leave_review()
        self.show_step(0)
        if not self.mods_card.expanded:
            self.mods_card.set_expanded(True, animate=False)   # what came in is in sight on How it plays
        from .common import NEW_WORLD
        opener = getattr(self.ctx, "open_view", None)
        if callable(opener):
            opener(NEW_WORLD)

    def features_available(self):
        features = getattr(getattr(self.ctx, "social", None), "features", None)
        return bool(getattr(features, "overrides", getattr(features, "available", False)))

    def library(self):
        from ..ark_profiles import Library
        from ..local import Paths
        root = getattr(getattr(self.ctx, "paths", None), "state", None)
        try:
            folder = (root or Paths.for_user().state) / "profiles"
        except KeyError:
            folder = None
        return Library(folder) if folder is not None else None

    def import_file(self):
        from .profiles_view import choose_file
        path = choose_file(self.window())
        if path:
            self.import_path(path)

    def import_path(self, path):
        from ..ark_profiles import ImportProblem
        from .profiles_view import read_file
        try:
            profile = read_file(path)
        except (ImportProblem, OSError) as error:
            self.say_problem(str(error) if isinstance(error, ImportProblem) else "Connect couldn’t read that file.")
            return
        self.review(profile)

    def paste_settings(self):
        from ..ark_profiles import ImportProblem, read
        from .profiles_view import PasteDialog
        dialog = PasteDialog(self.window())
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        try:
            profile = read("", dialog.text.toPlainText())
        except ImportProblem as error:
            self.say_problem(str(error))
            return
        self.review(profile)

    def open_library(self):
        from .profiles_view import LibraryDialog
        library = self.library()
        if library is None:
            return
        from .mods_kinds import share_profile
        toast = getattr(self.ctx, "toast", None) or (lambda *_words: None)
        dialog = LibraryDialog(self.window(), library,
                               share=lambda profile, name: share_profile(self.window(), self.ctx, profile, toast, name))
        accepted = dialog.exec() == Dialog.DialogCode.Accepted
        if getattr(self, "list_source", None) is not None:
            self.list_source.read_local()   # one may have been deleted
        if accepted and dialog.chosen is not None:
            self.review(dialog.chosen)

    def review(self, imported):
        """Review import, a page of the flow in place of How it plays (it fades through). Back returns
        without a change; Use puts the kept groups into the draft, with Undo."""
        from ..components import slide_in
        from .profiles_view import REVIEW_TITLE, ReviewPanel
        if self.reviewing is not None:
            self.reviewing.deleteLater()
        panel = ReviewPanel(imported, draft_profile(self.draft), self.features_available())
        panel.changed.connect(self.check)
        self.review_box.addWidget(panel)
        self.reviewing = panel
        self.pages.setCurrentIndex(self.pages.count() - 1)
        self.step_title.setText(REVIEW_TITLE)
        self.dots.hide()
        self.problem.hide()
        self.back_button.setText("Back")
        from PySide6.QtGui import QIcon
        self.next_button.setIcon(QIcon())
        self.back_link.setText("New world")
        self.back_link.setAccessibleName("Back to New world")
        self.check()
        slide_in(self.pages, 0)

    def leave_review(self, use=False):
        from ..ark_profiles import apply
        from ..components import slide_in
        panel, self.reviewing = self.reviewing, None
        if panel is None:
            return
        if use:
            self.take_profile(apply(panel.current, panel.imported, panel.keep()), undo=True)
        panel.hide()
        panel.deleteLater()
        self.back_link.setText("Worlds")
        self.back_link.setAccessibleName("Back to Worlds")
        self.dots.show()
        self.show_step(1)
        slide_in(self.pages, 0)

    def take_profile(self, profile, undo=False):
        # 0.5.0: the same check Game Studio runs when the host writes the INIs: a profile carrying a password, a
        # key, a web address or a line the host can't apply never goes into the new world.
        from ..ark_profiles import overrides
        from ..ini_safety import profile_problem
        from .mods_parts import world_refusal
        problem = profile_problem(*overrides(profile))
        if problem is not None:
            if getattr(self, "quick", None) is not None:
                self.quick_problem = world_refusal(problem)   # said in the short sheet, not in a second dialog
                return False
            self.say_problem(world_refusal(problem))
            return False
        before = self.draft
        self.draft = draft_from_profile(self.draft, profile)
        self.mod_picker.set_settings_source("")   # an import's now; a list's pick names itself right after
        self.sync_controls()
        if undo:
            self.ctx.toast("Settings imported", "Your world uses them now.", "success",
                           ("Undo", lambda d=before: self.undo_to(d)))
        self.undo_draft = before
        return True

    def undo_to(self, draft, settings_source=None):
        self.draft = draft
        if settings_source is not None:
            self.mod_picker.set_settings_source(settings_source)
        self.sync_controls()

    # Back to game defaults (build26) --------------------------------------------------------------
    def start_over(self):
        """Start over: the whole step back to the game's defaults. Clears the play style (Game defaults), PvE
        and Family Sharing, every changed setting, all mod settings, the resource rows and the extra lines. The
        mods, the map and the name stay. One Undo puts it all back."""
        before, source = self.draft, self.mod_picker.settings_from
        if started_over(before) == before:
            return False
        self.draft = started_over(before)
        self.mod_picker.set_settings_source("")
        self.sync_controls()
        self.ctx.toast("Started over", "Settings, mod settings, resource rows and extra lines are back to game "
                       "defaults. Your mods stay.", "success",
                       ("Undo", lambda d=before, s=source: self.undo_to(d, s)))
        return True

    def reset_mod_settings(self, info=None):
        """Reset to game default: one mod's settings (``info``), or every mod's. The lines are taken out of the
        draft, so the mod runs on its own defaults. Nothing else changes."""
        before = self.draft
        if info is None:   # every mod Connect has a form for, in the world or kept aside
            from ..ark_profiles import mod_infos
            known = mod_infos()
            self.draft = replace(before, sections=tuple(
                (name, pairs) for name, pairs in before.sections if name.casefold() not in known))
            words = "All mod settings"
        else:
            self.draft = replace(before, sections=tuple(
                (name, pairs) for name, pairs in before.sections if name.casefold() != info.section.casefold()))
            words = info.name
        if self.draft == before:
            return False
        self.fill_mod_settings()
        self.update_preview()
        self.ctx.toast(f"{words}: back to game default", "", "success",
                       ("Undo", lambda d=before: self.undo_to(d)))
        return True

    def sync_controls(self):
        """Every control of How it plays shown from the draft again (after an import or an Undo)."""
        draft = self.draft
        card_now = self.styles.get(draft.style)
        if card_now is not None and not card_now.isChecked():   # an Undo or Start over moved the play style
            for card_ in self.styles.values():
                card_.blockSignals(True)
            card_now.setChecked(True)
            for card_ in self.styles.values():
                card_.blockSignals(False)
                card_.update()
            self.adjust.set_summary(f"Every setting, starting from {style_words(draft.style)}")
        for control, value in ((self.pve, draft.pve), (self.family, draft.family)):
            blocked = control.blockSignals(True)
            control.setChecked(value)
            control.blockSignals(blocked)
        blocked = self.mod_picker.blockSignals(True)
        self.mod_picker.set_mods(draft.mods)
        self.mod_picker.blockSignals(blocked)
        self.mods_card.set_summary(mods_words(draft.mods))
        tile = self.tiles.get(draft.map_name)
        if tile is not None and not tile.isChecked():
            tile.setChecked(True)   # pick_map follows, with the paid note and the editor's map
        if self.editor is not None:
            from ..ark_catalog import engram_in_other
            self.editor.load(style_settings(draft.style), dict(draft.edits), map_id(draft.map_name),
                             engram_in_other(draft.other))
        self.fill_mod_settings()
        self.update_preview()
        self.check()

    def fill_mod_settings(self):
        from ..ark_profiles import GATED, mod_infos
        while self.mod_settings_box.count():
            item = self.mod_settings_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        infos = mod_infos()
        # Only values that are set, and only for mods that are in the world (build22: "21 values in 5 mods"
        # with no mod chosen were an import's lines, left behind when its mods were taken out)
        shown = [(infos.get(name.casefold()), pairs) for name, pairs in world_sections(self.draft)]
        shown = [(info, pairs) for info, pairs in shown if info is not None]
        parked = [infos[name.casefold()] for name, _pairs in parked_sections(self.draft)]
        held = bool(self.draft.resources or self.draft.sections or self.draft.other)
        self.mod_reset_buttons = {}
        for info, pairs in shown:
            row = SettingRow(info.name, f"{len(pairs)} setting" + ("" if len(pairs) == 1 else "s") +
                             (f" · {info.in_game_note}" if info.in_game_note else ""))
            row.controls.addWidget(button("Configure", lambda _=False, i=info: self.configure_mod(i), "secondary"))
            back = button(RESET_DEFAULT, lambda _=False, i=info: self.reset_mod_settings(i), "secondary", "Refresh")
            back.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            back.setAccessibleName(f"{RESET_DEFAULT}: {info.name}")
            row.controls.addWidget(back)
            self.mod_reset_buttons[info.workshop_id] = back
            self.mod_settings_box.addWidget(row)
        self.parked_line = None
        if parked:
            count = f"{len(parked)} mod" + ("" if len(parked) == 1 else "s")
            self.parked_line = label(f"Settings for {count} that {'isn’t' if len(parked) == 1 else 'aren’t'} in "
                                     "this world are kept aside: " + ", ".join(info.name for info in parked)
                                     + ". They aren’t used unless you add the mod.", "small", wrap=True)
            self.mod_settings_box.addWidget(self.parked_line)
        self.reset_all_button = None
        if shown or parked:
            self.reset_all_button = button(RESET_ALL_MODS, lambda _=False: self.reset_mod_settings(), "secondary",
                                           "Refresh")
            self.reset_all_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.mod_settings_box.addWidget(self.reset_all_button, 0, Qt.AlignmentFlag.AlignLeft)
        if held and not self.features_available():
            self.mod_settings_box.addWidget(label(GATED, "small", wrap=True))
        fields = sum(len(pairs) for _info, pairs in shown)
        self.mod_settings_card.set_summary(
            f"{fields} value{'' if fields == 1 else 's'} in {len(shown)} mod" + ("" if len(shown) == 1 else "s")
            if shown else ADD_MODS_FIRST)
        self.mod_settings_card.setVisible(bool(shown or parked))
        lines = len(self.draft.resources) + len(self.draft.other)
        self.held_line.setText(GATED if held and not self.features_available() else "")
        self.held_line.setVisible(held and not self.features_available() and bool(lines) and not shown)
        self.show_brought()

    def show_brought(self):
        """ "From an import or your changes: 33 settings · 21 mod settings · 10 resource rows", with Start over,
        while How it plays differs from the game's defaults."""
        if not hasattr(self, "start_over_row"):
            return
        parts = [f"{count} {what if count != 1 else what.rstrip('s')}" for what, count in brought(self.draft).items()]
        words = "On this step: " + " · ".join(parts) if parts else "This step differs from the game’s defaults."
        differs = started_over(self.draft) != self.draft
        if differs and self.brought_line.text() != words:
            self.brought_line.setText(words)
        if self.start_over_row.isHidden() == differs:
            self.start_over_row.setVisible(differs)

    def configure_mod(self, info):
        from ..ark_profiles import set_field
        from .profiles_view import ModFieldsDialog
        values = dict(dict(self.draft.sections).get(info.section, ()))
        dialog = ModFieldsDialog(self.window(), info, values, self.features_available())
        from .mods_list_settings import Asker, add_request_more
        add_request_more(dialog, Asker(self, self.ctx), info)   # "Request more settings", as on a list's page
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        profile = draft_profile(self.draft)
        fields = {f.key: f for f in info.fields}
        new = dialog.result_values()
        for key, text in new.items():
            if values.get(key) != text and key in fields:
                field = fields[key]
                value = text.strip().casefold() in ("true", "1") if field.type == "bool" else int(text)
                if field.type == "bool" and field.invert:
                    value = not value
                profile = set_field(profile, info.section, field, value)
        self.draft = replace(self.draft, sections=profile.sections)
        self.fill_mod_settings()
        self.update_preview()

    def save_profile(self):
        """Save as a profile: into the lists of the account (Mods, My lists) once sharever.app has them, so it
        can be shared, published and used on another PC; on this PC only until then."""
        from .profiles_view import ACCOUNT_LINE, SaveDialog
        source = getattr(self, "list_source", None)
        if source is not None and source.live:
            dialog = SaveDialog(self.window(), clean_name(self.draft.name), ACCOUNT_LINE)
            if dialog.exec() == Dialog.DialogCode.Accepted:
                self.save_profile_online(dialog.kind, dialog.name.text().strip())
            return
        library = self.library()
        if library is None:
            return
        dialog = SaveDialog(self.window(), clean_name(self.draft.name))
        if dialog.exec() == Dialog.DialogCode.Accepted:
            try:
                library.save(draft_profile(self.draft), dialog.kind, dialog.name.text())
            except OSError:
                self.say_problem("Connect couldn’t save the profile. Check that it can write to your user folder.")
                return
            if getattr(self, "list_source", None) is not None:
                self.list_source.read_local()
            self.ctx.toast("Profile saved", f"Find it in the Mods card, under {USE_LISTS_WORDS}.", "success")

    def save_profile_online(self, kind, name):
        """modlists/save with the draft as a list of ``kind`` (mods, settings or world); Connect checks it first."""
        from .mods_kinds import share_parts, share_problem
        from .mods_parts import kind_words, refusal_words
        source = self.list_source
        profile = replace(draft_profile(self.draft), kind=kind)
        title = (name or profile.name or kind_words(kind))[:80]
        words = share_problem(profile)
        if words:
            self.ctx.toast(f"{title} wasn’t saved", words, "error")
            return False
        _kind, entries, settings = share_parts(profile)

        def made(full):
            source.start(fresh=True)
            self.ctx.toast(f"{kind_words(full.kind)} saved", f"{full.name} is in My lists, under Mods. Share or "
                                                           "publish it from there.", "success")

        def failed(error):
            self.ctx.toast(f"{title} wasn’t saved", refusal_words(error) or source.model.words(error), "error")

        return source.model.create_list(title, entries, made, failed, kind=kind, settings=settings)

    def view_ini(self):
        from .profiles_view import ViewIniDialog
        ViewIniDialog(self.window(), draft_profile(self.draft)).exec()

    def say_problem(self, text):
        from ..components import dialog
        dialog(self.window(), "Couldn’t import that", text, warning=True)

    def drag_enter(self, event):
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()

    def drop_files(self, event):
        mime = event.mimeData()
        paths = [url.toLocalFile() for url in mime.urls() if url.isLocalFile()]
        event.acceptProposedAction()
        if paths:
            self.import_paths(paths)
        elif mime.hasText():
            from ..ark_profiles import ImportProblem, read
            try:
                self.review(read("", mime.text()))
            except ImportProblem as error:
                self.say_problem(str(error))

    def import_paths(self, paths):
        """One or more dropped files as one import (a server folder's two INI files together)."""
        from ..ark_profiles import ImportProblem, merge
        from .profiles_view import read_file
        found = None
        for path in paths[:4]:
            try:
                part = read_file(path)
            except (ImportProblem, OSError) as error:
                self.say_problem(str(error) if isinstance(error, ImportProblem) else "Connect couldn’t read that file.")
                return
            found = part if found is None else merge(found, part)
        if found is not None:
            self.review(found)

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
            from ..ark_catalog import engram_in_other, other_with_engram
            self.editor = SettingsEditor(map_id(self.draft.map_name), style_settings(self.draft.style),
                                         dict(self.draft.edits), engram_in_other(self.draft.other))
            self.editor.changed.connect(lambda edits: self.change(edits=tuple(sorted(edits.items()))))
            # Engram points per level are Game.ini lines (one per level), kept with the draft's other lines.
            self.editor.engram_changed.connect(
                lambda points: self.change(other=other_with_engram(self.draft.other, points)))
            self.adjust_box.addWidget(self.editor)
        return self.editor

    def style_clicked(self, style):
        """A press on the play style that is chosen already. An import leaves Game defaults chosen with its
        settings on top ("Game defaults, adjusted"), so there was nothing to press to get the defaults back
        (build22). Now the press on the chosen card starts that play style again, as picking it does."""
        draft = self.draft
        if style != draft.style or not hasattr(self, "adjust"):
            return
        held = style == "defaults" and bool(draft.resources or draft.sections or draft.other)
        if draft.edits or draft.pve != STYLE_PVE.get(style, True) or held:
            source = self.mod_picker.settings_from
            self.pick_style(style)
            if not held:   # pick_style says it itself when it clears what an import brought
                self.ctx.toast(f"Back to {style_words(style)}", "Your changed settings were cleared.", "success",
                               ("Undo", lambda d=draft, s=source: self.undo_to(d, s)))

    def pick_style(self, style):
        """Another starting point: its PvE, its values, no edits; Custom opens the editor."""
        if not hasattr(self, "adjust"):
            self.change(style=style)   # still being built
            return
        self.pve.blockSignals(True)
        self.pve.setChecked(STYLE_PVE.get(style, True))
        self.pve.blockSignals(False)
        before, source = self.draft, self.mod_picker.settings_from
        held = bool(before.resources or before.sections or before.other)
        if style == "defaults" and held:
            # Game defaults means the game's defaults: what an import or a profile brought goes too (its mod
            # settings, resource rows and extra lines), said in a message with Undo. Never left behind unseen.
            self.change(style=style, pve=STYLE_PVE.get(style, True), edits=(), resources=(), sections=(), other=())
            self.mod_picker.set_settings_source("")
            self.fill_mod_settings()
            self.ctx.toast("Back to game defaults", "The imported settings, mod settings, resource rows and extra "
                           "lines were cleared. Your mods stay.", "success",
                           ("Undo", lambda d=before, s=source: self.undo_to(d, s)))
        else:
            self.change(style=style, pve=STYLE_PVE.get(style, True), edits=())
        if self.editor is not None:
            self.editor.restart(style_settings(style), map_id(self.draft.map_name),
                                () if style == "defaults" and held else None)
        if style == "custom" and not self.adjust.expanded:
            self.adjust.set_expanded(True)
        self.adjust.set_summary(f"Every setting, starting from {style_words(style)}")

    def build_who_step(self):
        step = QWidget()
        box = QVBoxLayout(step)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(14)
        # One group across the three cards: each radio sits in its own card, so Qt's automatic exclusivity
        # (siblings only) never tied them together and two could be on at once (build13, the owner).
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
        before = self.draft
        self.draft = replace(self.draft, **values)
        if "mods" in values and before.sections and hasattr(self, "mod_settings_card"):
            self.mods_changed(before)
        if hasattr(self, "start_over_row") and values.keys() & {"style", "pve", "family", "edits", "other"}:
            self.show_brought()
        if "who" in values and hasattr(self, "crew_details"):
            # Only the chosen card shows its own controls (friends to pick, a crew), so nothing else looks set.
            self.friend_details.setVisible(self.draft.who == "friends")
            self.crew_details.setVisible(self.draft.who == "crew")
        if not hasattr(self, "preview"):
            return   # still being built
        self.update_preview()
        self.check()

    def mods_changed(self, before):
        """A mod taken out of the world takes its settings with it, said in a message with Undo (which puts the
        mod and its settings back). A mod that came in may bring settings that were kept aside for it."""
        from ..ark_profiles import mod_infos
        now = {mod_id for mod_id, _title, _on in self.draft.mods}
        gone = [mod_id for mod_id, _title, _on in before.mods if mod_id not in now]
        after = without_mods_sections(self.draft, gone) if gone else self.draft
        if after != self.draft:
            names = [info.name for info in mod_infos().values()
                     if info.workshop_id in gone and info.section.casefold() in
                     {name.casefold() for name, _pairs in before.sections}]
            self.draft = after
            self.ctx.toast("Mod settings removed", ", ".join(names) + ": the settings went with the mod.", "info",
                           ("Undo", lambda d=before: self.undo_to(d)))
        self.fill_mod_settings()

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
        if getattr(self, "reviewing", None) is not None:
            self.next_button.setText(self.reviewing.use_text())
            self.next_button.setEnabled(bool(self.reviewing.keep()))
            return
        problem = self.problem_now()
        self.next_button.setEnabled(not problem)
        typed = self.step != 0 or bool(self.draft.name)
        self.problem.setText(problem.strip())
        show_if(self.problem, bool(problem.strip()) and typed)
        self.offline.setVisible(self.step == 2 and appears_offline(self.ctx))

    # Moving
    def show_step(self, index):
        direction = index - self.step if isinstance(getattr(self, "step", None), int) else 0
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
        if index == 1 and getattr(self, "list_source", None) is not None:
            self.list_source.start(fresh=True)   # my lists as they are now: one made a minute ago is there
        self.update_preview()
        self.check()
        if index == 0:
            self.name_field.setFocus()
        if direction:
            from ..components import slide_in
            slide_in(self.pages, direction)   # the next step in from the right, the one before from the left

    def go_on(self):
        if self.reviewing is not None:
            if self.reviewing.keep():
                self.leave_review(use=True)
            return
        if self.creating or self.problem_now():
            return
        if self.step < len(STEPS) - 1:
            self.show_step(self.step + 1)
        else:
            self.create()

    def back_one(self):
        """The mouse's back button: the step before, or out of the flow from its first step (asking first when
        something was filled in)."""
        if self.creating:
            return True
        if self.reviewing is not None:
            self.leave_review()
            return True
        editor = self.editor
        if self.step == 1 and editor is not None and editor.isVisible() and editor.back_one():
            return True   # a settings category or a search: back to the category grid first
        self.go_back()
        return True

    def go_back(self):
        if self.creating:
            return
        if self.reviewing is not None:
            self.leave_review()
            return
        if self.step == 0:
            self.close_flow()
        else:
            self.show_step(self.step - 1)

    def close_flow(self):
        """Cancel, Esc or ‹ Worlds: straight back when nothing was filled in, else Discard this new world?"""
        if self.creating:
            return
        if self.reviewing is not None:   # ‹ New world or Esc on Review import: back to How it plays
            self.leave_review()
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
            editor = self.editor
            if self.step == 1 and editor is not None and editor.isVisible() and editor.back_one():
                return
            self.close_flow()
            return
        super().keyPressEvent(event)

    def reset(self):
        self.draft = Draft()
        self.name_field.clear()
        self.tiles["The Island"].setChecked(True)
        self.styles["defaults"].setChecked(True)
        if self.editor is not None:
            self.editor.restart({}, map_id("The Island"), engram=())
        if self.adjust.expanded:
            self.adjust.set_expanded(False, animate=False)
        self.mod_picker.set_mods(())
        self.mod_picker.forget_list()
        self.mod_picker.set_settings_source("")
        if self.mods_card.expanded:
            self.mods_card.set_expanded(False, animate=False)
        self.pve.setChecked(True)
        self.family.setChecked(True)
        self.friends_card.setChecked(True)
        self.crew_name.clear()
        self.draft = Draft()
        self.fill_mod_settings()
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
        words = error or "The world wasn’t created. Try again."
        self.problem.setText(words)
        self.problem.show()
        quick, self.quick = self.quick, None
        if quick is not None:
            self.restore_kept()   # the short sheet says why; a New world left half done is back as it was
            quick[1](words)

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
                # A refusal that names what was refused needs no code after it; the general line keeps it.
                named = code == "invalid_request" and error and error != PARITY_ERRORS.get(code)
                self.fail(f"{error} ({code})" if error and code and not named else error)
                return
            self.link_list(world_id)
            self.done(world_id)

        def no_answer():
            if self.attempt is not token:
                return
            self.attempt = None
            self.find_or_retry(body["name"], crew_id, retried)

        social = self.social()
        if social is None or not social.call("worlds/create", body, created, "create this world"):
            self.fail("")
            return
        QTimer.singleShot(ANSWER_WAIT_MS, self, no_answer)

    def link_list(self, world_id):
        """A world made from a list, unchanged, is linked to it (worlds/modlist): "follow" with Follow updates
        on (a new version goes in at the world's next start, as Use in a world's "Follow new versions"), "pinned"
        to that revision with it off. A world whose mods were changed afterwards isn't linked, and the Mods card
        says so. Off the UI thread; a failure is logged and the world keeps its mods either way."""
        picker = getattr(self, "mod_picker", None)
        link = picker.list_link() if picker is not None else None
        source = getattr(picker, "source", None)
        if not link or source is None or not source.live:
            return False
        api = source.model.api
        import logging
        from ..background import read_later
        from ..mods_api import ModsError

        def work():
            try:
                api.link_world(str(world_id), link[0], revision=link[1], sync=link[2])
                return None
            except (ModsError, OSError, ValueError) as error:
                return getattr(error, "code", type(error).__name__)

        def done(problem):
            logging.getLogger("sharever_connect.create_world").info(
                "worlds/modlist %s", "ok" if problem is None else f"failed: {problem}")

        read_later(source, f"link {world_id}", work, done)
        return True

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

        social = self.social()
        if social is None or not social.call("worlds/list", {}, listed, "load your worlds"):
            # Not linked or signed in any more: nothing will answer, so the flow must not stay locked on
            # "Creating…" (Back, Esc and Cancel all wait while it creates).
            self.fail("Connect couldn’t tell whether the world was created. Look in Worlds before trying again.")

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
        missing = left_out_words(draft_settings(self.draft)[1])
        quick, self.quick = self.quick, None
        if quick is not None:
            quick[0](world_id)   # the sheet closes; the world opens below as from the full flow
        self.creating = False
        self.still.stop()
        self.draft = Draft()
        self.reset()
        self.restore_kept()   # the short sheet made this world: a New world left half done is still there
        if missing:
            self.ctx.toast(f"{name} was created, with settings left out", missing, "warning")
        else:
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
