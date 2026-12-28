"""New world, on one page (0.5.6): its name, its map, how it plays and who can play.

Everything but the name has a good answer already, so a name and Create world are enough. Create world sits in a bar
docked under the page (CreateStrip), in sight wherever the page is scrolled to; the bar also says in one line what is
being made, or what is missing. Mods and all other settings wait folded.
Nothing goes to the server until Create world: then one worlds/create with this PC as the host (a new crew first, when
one is asked for), and the invites one by one after it. worlds/create has no repeat guard on the server, so when an
answer doesn't come Connect reads the world list before it tries again: a double click or a slow answer never makes two
worlds. Then the world's page opens with "World created. One more step before you can play." and Get this PC ready as
its main button.
"""

import logging
from dataclasses import dataclass, replace
from types import SimpleNamespace

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QGridLayout, QHBoxLayout, QLineEdit,
                               QSizePolicy, QVBoxLayout, QWidget)

from .. import level_lines
from ..ark_catalog import NEW_WORLD
from ..components import (COLORS, Column, Dialog, IconTile, OneLine, SettingRow, Toggle, button, card, hint, in_one_frame, label,
                          set_shown, show_if)
from ..page_trail import go_up
from ..pages import header, page
from ..painting import ends_painters
from ..social_qt import PARITY_ERRORS
from ..theme import Select
from .common import WORLDS
from .docked import DockedStrip
from .setting_rows import Row
from .settings_editor import FAMILY_TEXT, FAMILY_TITLE, PVE_TEXT, PVE_TITLE

log = logging.getLogger(__name__)

NAME_LIMIT = 60
COUNTER_FROM = 50
FRIENDS_LIMIT = 20
WORLDS_LIMIT = 50
ANSWER_WAIT_MS = 20_000     # no answer by then: read the list before trying again
STILL_WORKING_MS = 10_000
ONLINE_LOOKS = 16           # half a second apart, after Go online
SEARCH_FROM = 8             # more friends than this: a search field over the list

PARTS = ("name", "play", "who", "mods", "settings")   # show_part
PAID_NOTE = "Everyone who joins needs to own this map."
MAP_NOTE = "You can’t change the map after the first start."
NAME_MISSING, CREW_MISSING = "Name your world first.", "Name your crew first."
# Where a world starts: simple_settings' three paces and the 1000x table. Each is only a starting point.
STYLES = (("defaults", "Official", 1), ("relaxed", "Relaxed", 2), ("boosted", "Boosted", 3),
          ("pvp1000", "1000x PvP", "Rocket"))
STYLE_PVE = {"pvp1000": False}   # where PvE starts, when not on
ADJUST_TITLE = "Settings"
# build13 (the owner): three choices, one at a time. Only the crew gets the save.
SOLO_CHOICE = "Only me"
FRIENDS_CHOICE = "Friends"
PRIVACY = {"solo": "private", "friends": "invite", "crew": "crew"}
CREW_CHOICE = "My crew"
WHO_WHY = ("Friends you pick can join.\nIn a crew everyone can join, and any of their PCs can host.")
NO_FRIENDS = "No friends yet. You can invite them later from the world’s page."
OFFLINE_TEXT = "You’re offline, and an offline PC can’t host. Go online to create this world."
OFFLINE_SHORT = "An offline PC can’t host. Go online first."
ALREADY_CREATING = "A world is already being created. Wait for it to finish."
CHOOSE_LIST, ADD_MODS = "Use a mod list", "Add mods"   # on the Mods card while the world has none
ADD_MODS_FIRST = "Add mods to change their settings"
RESET_DEFAULT = "Reset to game default"
RESET_ALL_MODS = "Reset all mod settings to game default"
START_OVER = "Start over"
START_FROM = "Start from…"
USE_PROFILE, USE_SETTINGS = "Use a world profile", "Use a settings profile"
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
    game_admin: bool = True       # its creator is an admin in ARK (own_admin)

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
        return "You already have a world with this name."
    return ""


def style_words(style):
    return next((item[1] for item in STYLES if item[0] == style), "Custom")


def style_settings(style):
    """The preset's own values, before the switches and the player's edits."""
    from ..ark_catalog import PVP_1000
    from ..simple_settings import pace_values
    if style == "pvp1000":
        return dict(PVP_1000)
    return pace_values({"relaxed": 1, "boosted": 2}[style]) if style in ("relaxed", "boosted") else {}


def adjusted(draft):
    """True once the player changed any setting of the chosen start."""
    return bool(draft.edits)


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
    return "Friends" if not count else f"{count} friend" + ("" if count == 1 else "s")


def draft_line(draft, crews=()):
    """What is being made, on one line: map, how it plays, who can play."""
    return " · ".join((draft.map_name, "PvE" if draft.pve else "PvP", play_words(draft) + mods_tail(draft.mods),
                       who_words(draft, crews)))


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


def read_import(paths):
    """Blocking (a worker thread): (Profile, "") of the files or the folder given, or (None, why not)."""
    from ..ark_profiles import ImportProblem, read_paths
    try:
        return read_paths(paths), ""
    except ImportProblem as error:
        return None, str(error)
    except Exception as error:   # noqa: BLE001 - said, or "Reading the import…" would stand there for good
        log.warning("An import could not be read: %s", type(error).__name__)
        return None, "Connect couldn’t read that file."


def draft_profile(draft):
    """The draft as an ark_profiles.Profile: what a review compares with."""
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


def lines_where(draft, keep):
    """(sections, other) of ``draft`` with only the lines ``keep(file, section, key)`` says yes to."""
    from ..mod_descriptor import GUS
    sections = tuple((name, tuple(pair for pair in pairs if keep(GUS, name, pair[0])))
                     for name, pairs in draft.sections)
    return (tuple((name, pairs) for name, pairs in sections if pairs),
            tuple(line for line in draft.other if keep(*line[:3])))


def owners(line):
    """The Workshop numbers of the mods a line (file, section, key) belongs to; none when Connect knows no mod
    for it."""
    from ..mod_descriptor import line_infos
    return {info.workshop_id for info in line_infos(*line)}


def world_lines(draft):
    """(sections, other) the new world gets. A mod Connect has a settings form for brings its lines only while that
    mod, or another one that uses them too, is among the world's mods (build22: an import's 21 mod values stayed
    counted, and would have been sent, with no mod chosen). A line Connect knows no mod for stays: it can't be
    told whose it is."""
    have = {mod_id for mod_id, _title, _on in draft.mods}
    return lines_where(draft, lambda *line: not owners(line) or bool(owners(line) & have))


def world_sections(draft):
    return world_lines(draft)[0]


def parked_infos(draft):
    """The mods that aren't in the world but have settings kept in the draft: not counted and not sent. They come
    to life when their mod is added, and Reset or Start over clears them."""
    from ..mod_descriptor import line_infos
    from ..mod_lines import ModLines
    have = {mod_id for mod_id, _title, _on in draft.mods}
    rows = ModLines.of_parts(*lines_where(draft, lambda *line: bool(owners(line)) and not owners(line) & have)).rows
    return list({info.workshop_id: info for info in (line_infos(*row[:3])[0] for row in rows)}.values())


def without_mods_lines(draft, mod_ids):
    """``draft`` without the lines of the mods ``mod_ids`` (a mod taken out takes its settings along). A line that
    another mod of the world uses too stays."""
    gone = {str(mod_id) for mod_id in mod_ids}
    have = {mod_id for mod_id, _title, _on in draft.mods} - gone
    sections, other = lines_where(draft, lambda *line: not owners(line) & gone or bool(owners(line) & have))
    return replace(draft, sections=sections, other=other)


def brought(draft):
    """What an import, a profile or the player's own edits put on How it plays beyond the game's defaults:
    {"settings", "mod settings", "resource rows", "extra lines": count}, only the ones above zero."""
    from ..mod_lines import ModLines
    levels, others = level_lines.in_other(draft.other), level_lines.without(draft.other)
    lines = [bool(owners(row[:3])) for row in ModLines.of_parts(draft.sections, others).rows]
    counts = {"settings": len(draft.edits) + len(levels), "mod settings": lines.count(True),
              "resource rows": len(draft.resources), "extra lines": lines.count(False)}
    return {what: count for what, count in counts.items() if count}


@dataclass(frozen=True)
class Picked:
    """What a profile picked at the top of How it plays put into the draft besides its mods (the picker knows
    those, ModPicker.brought), for Remove. A value the player changes since is his: it leaves this (still_picked).
    ``pve``, ``family`` and ``map_name`` are (what it was before, what the pick made it), when it changed it."""
    edits: tuple = ()
    resources: tuple = ()
    sections: tuple = ()
    other: tuple = ()
    pve: tuple | None = None
    family: tuple | None = None
    map_name: tuple | None = None

    @property
    def settings(self):
        """Any of the profile's settings are still in the draft (its map isn't one of them)."""
        return bool(self.edits or self.resources or any(pairs for _name, pairs in self.sections) or self.other
                    or self.pve or self.family)


def picked_from(before, after, earlier):
    """The Picked of a profile that took ``before`` to ``after``, its settings lines in place of all others.
    ``earlier``: the pick it replaced, whose switches and map go back to what they were before *it*. A value the
    player had set himself, the same as the profile's, stays his."""
    def moved(name):
        now, was = getattr(after, name), getattr(before, name)
        old = getattr(earlier, name)
        if old is not None and old[1] == was:
            was = old[0]
        return (was, now) if was != now else None

    lines = Picked(after.edits, after.resources, after.sections, after.other)
    own = still_picked(lines, without_pick(before, earlier))   # what he had set himself, the same here
    own_pairs = dict(own.sections)
    return Picked(tuple(pair for pair in lines.edits if pair not in own.edits),
                  tuple(row for row in lines.resources if row not in own.resources),
                  tuple((name, tuple(pair for pair in pairs if pair not in own_pairs.get(name, ())))
                        for name, pairs in lines.sections),
                  tuple(line for line in lines.other if line not in own.other),
                  moved("pve"), moved("family"), moved("map_name"))


def still_picked(picked, draft):
    """``picked`` without what the player has changed or taken out of ``draft`` since."""
    sections = dict(draft.sections)
    kept = tuple((name, tuple(pair for pair in pairs if pair in sections.get(name, ())))
                 for name, pairs in picked.sections)

    def held(name):
        value = getattr(picked, name)
        return value if value is not None and value[1] == getattr(draft, name) else None

    return Picked(tuple(pair for pair in picked.edits if pair in draft.edits),
                  tuple(row for row in picked.resources if row in draft.resources),
                  tuple((name, pairs) for name, pairs in kept if pairs),
                  tuple(line for line in picked.other if line in draft.other),
                  held("pve"), held("family"), held("map_name"))


def without_pick(draft, picked, mod_ids=()):
    """``draft`` without what a pick brought: the mods ``mod_ids`` and everything in ``picked``. What the player
    added or changed since stays; settings he changed for a mod that goes are kept aside (parked_infos)."""
    picked = still_picked(picked, draft)
    gone, brought_pairs = {str(mod_id) for mod_id in mod_ids}, dict(picked.sections)
    sections = tuple((name, tuple(pair for pair in pairs if pair not in brought_pairs.get(name, ())))
                     for name, pairs in draft.sections)
    back = {name: getattr(picked, name)[0] for name in ("pve", "family", "map_name")
            if getattr(picked, name) is not None}
    return replace(draft, mods=tuple(mod for mod in draft.mods if mod[0] not in gone),
                   edits=tuple(pair for pair in draft.edits if pair not in picked.edits),
                   resources=tuple(row for row in draft.resources if row not in picked.resources),
                   sections=tuple((name, pairs) for name, pairs in sections if pairs),
                   other=tuple(line for line in draft.other if line not in picked.other), **back)


def started_over(draft):
    """``draft`` with How it plays back at the game's defaults: Game defaults, PvE and Family Sharing as a new
    world has them, no changed setting, no mod settings, no resource rows and no extra lines. The name, the map,
    the mods and who plays stay."""
    return replace(draft, style="defaults", pve=True, family=True, edits=(), resources=(),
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
    sections, other = world_lines(draft)   # never a mod's settings without the mod
    if draft.resources or sections or other:
        # Only sent once Sharever's server can store them: SocialModel strips these fields until then.
        from ..ark_profiles import overrides
        gus, game = overrides(replace(draft_profile(draft), sections=sections, other=other))
        if gus:
            body["iniOverrides"] = gus
        if game:
            body["gameIniOverrides"] = game
    return body


def mods_words(mods):
    used = sum(1 for _id, _title, on in mods if on)
    if not mods:
        return ""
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
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)   # paint_choice: drawn again as the pointer comes and goes
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(22, 20, 22, 20)
        self.box.setSpacing(8)
        self.toggled.connect(lambda _on: self.update())

    def sizeHint(self):   # noqa: N802
        return self.box.sizeHint()

    def minimumSizeHint(self):   # noqa: N802
        return self.box.minimumSize()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_choice(painter, self, 12)


def paint_choice(painter, button_, radius):
    """The frame of something to choose: accent when chosen, a calm lighter fill under the pointer."""
    chosen = button_.isChecked()
    painter.setPen(QPen(QColor(COLORS["accent" if chosen else "border"]), 1))
    lit = button_.underMouse() and button_.isEnabled()
    painter.setBrush(QColor(229, 32, 46, 31) if chosen else QColor(COLORS["hover" if lit else "elevated"]))
    painter.drawRoundedRect(QRectF(button_.rect()).adjusted(.5, .5, -.5, -.5), radius, radius)


class Tile(ChoiceCard):
    """A choice in one glance: a picture (bars or an icon) and its name."""

    def __init__(self, title, mark):
        super().__init__(title)
        self.setText(title)   # its words are painted by its labels
        from .settings_board import Bars
        self.box.setContentsMargins(16, 14, 16, 14)
        row = QHBoxLayout()
        row.setSpacing(14)
        row.addWidget(Bars(mark) if isinstance(mark, int) else IconTile(mark, 32), 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(label(title, "row-heading", wrap=True), 1)
        self.box.addLayout(row)
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        # Its words' own width is a wish, not a minimum (a button's default): the tiles share the row equally.
        self.setSizePolicy(QSizePolicy.Policy.Ignored, self.sizePolicy().verticalPolicy())


class FriendChip(PickOnPress, QAbstractButton):
    """A friend to invite: face and name, a press picks them."""

    FACE = 28

    def __init__(self, person):
        super().__init__()
        from .friends import Avatar
        self.label = person.label   # no button text: an "&" in it would become a shortcut
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAccessibleName(person.label)
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 16, 6)
        row.setSpacing(10)
        row.addWidget(Avatar(person, self.FACE))
        self.name = OneLine(person.label, "row-title")
        self.name.setMaximumWidth(360)
        row.addWidget(self.name)
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.toggled.connect(lambda _on: self.update())

    def sizeHint(self):   # noqa: N802
        return self.layout().sizeHint()

    def minimumSizeHint(self):   # noqa: N802
        return self.sizeHint()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_choice(painter, self, self.height() / 2)


class CreateStrip(DockedStrip):
    """The bar under New world: the map, the name, what is being made or what is missing, and Create world."""

    PICTURE_FROM = 720   # narrower, the name gets the picture's room

    def __init__(self, stack, index, view, room=lambda height: None):
        super().__init__(stack, index, view, room)
        self.setObjectName("createStrip")
        self.row.addWidget(view.bar, 1)
        self.thumb = view.thumb

    def follow(self):
        self.fold(self.here())

    def place(self):
        super().place()
        set_shown(self.thumb, self.card.width() >= self.PICTURE_FROM)


class MapThumb(QWidget):
    """The chosen map's picture, small."""

    def __init__(self, width, height):
        super().__init__()
        self.setFixedSize(width, height)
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
    def paintEvent(self, _event):   # noqa: N802
        if self.art is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(rect, 8, 8)
        painter.setClipPath(shape)
        self.art.draw(painter, rect)


class NewWorldSubject:
    """The world being made, for Mod Doctor (build27): the Mods step's mods and the settings worlds/create would
    send, both as they stand when asked. A fix changes the step's mods; nothing is on sharever.app yet."""

    where = "new"
    blocked = ""
    can_edit = True
    shows_settings = True

    def __init__(self, view):
        self.view = view

    @property
    def name(self):
        return clean_name(self.view.draft.name) or "New world"

    @property
    def mods(self):
        from ..mods_api import ModEntry
        return tuple(ModEntry(mod_id, (title or "")[:120], bool(on))
                     for mod_id, title, on in self.view.mod_picker.value())

    @property
    def map_id(self):
        from ..mods_ai import MAP_ID
        value = map_id(self.view.draft.map_name)
        return value if isinstance(value, str) and MAP_ID.fullmatch(value) else None

    @property
    def settings(self):
        return dict(draft_settings(self.view.draft)[0])

    def open_settings(self, keys):
        return self.view.show_settings(keys)

    def has_setting(self, keys):
        from .mods_doctor import setting_known
        return setting_known(keys, self.map_id)

    def undo(self):
        """The step's own Undo, for a fix about to be made: it puts the step back to how it is now."""
        was = self.view.snapshot()
        return lambda: self.view.undo_to(was)

    def apply(self, owner, mods, done):
        picker = self.view.mod_picker
        have = {mod[0] for mod in picker.value()}
        picker.own(entry.id for entry in mods if entry.id not in have)
        picker.set_mods(tuple((entry.id, entry.label, entry.enabled) for entry in mods))
        done(None, "The new world’s mods changed.")


def part_card(title, tip=""):
    """A card of the page with its heading: (the card, its column, the heading's row)."""
    frame, column = card(spacing=14, margins=(24, 18, 24, 20))
    head = QHBoxLayout()
    head.setSpacing(6)
    head.addWidget(label(title, "card-title"))
    if tip:
        head.addWidget(hint(tip), 0, Qt.AlignmentFlag.AlignVCenter)
    head.addStretch(1)
    column.addLayout(head)
    return frame, column, head


class TileRow(QWidget):
    """Tiles side by side, each as wide as the others; two to a row where they would get narrow."""

    LEAST = 200

    def __init__(self, tiles):
        super().__init__()
        self.tiles = list(tiles)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(12)
        self.columns = 0
        self.place(len(self.tiles))

    def place(self, columns):
        if columns == self.columns:
            return
        for tile in self.tiles:
            self.grid.removeWidget(tile)
        for column in range(max(columns, self.columns)):
            self.grid.setColumnStretch(column, 1 if column < columns else 0)
        self.columns = columns
        for index, tile in enumerate(self.tiles):
            self.grid.addWidget(tile, *divmod(index, columns))

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        fits = (self.width() + 12) // (self.LEAST + 12) >= len(self.tiles)
        self.place(len(self.tiles) if fits or len(self.tiles) == 3 else 2)


class CreateWorldView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.draft = Draft()
        self.crews_seen = set()   # ids of the crews that were in the list since this page opened
        self.creating = False
        self.left_out = frozenset()   # the switches the profile in use doesn't name (say_left_out)
        self.picked = Picked()     # what the profile in use brought besides its mods (Remove)
        self.pick_was = None       # the page as it was while a list is going in (the pick's Undo)
        self.started_at = 0.0
        self.attempt = None
        self.reviewing = None
        self.reading = None        # an import on its way in (import_paths)
        self.setObjectName("page")
        widget, layout = page()
        kept = layout.contentsMargins()
        layout.setContentsMargins(kept.left(), kept.top(), kept.right(), 16)   # the docked bar has its own room
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.back_link = button("Worlds", self.go_back, "link", "Back")
        self.back_link.setAccessibleName("Back to Worlds")
        layout.addWidget(self.back_link, 0, Qt.AlignmentFlag.AlignLeft)
        self.title, _summary, tools = header(layout, "New world")
        # What fills the whole page stands over it: a world profile, another world, or files
        self.whole_tools = QWidget()
        whole = QHBoxLayout(self.whole_tools)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(10)
        self.profile_button = button(USE_PROFILE, lambda _checked=False: self.choose_list("world"), "secondary", "Worlds")
        self.from_button = button(START_FROM, self.open_start_from, "secondary", "Expand")
        self.from_button.setAccessibleName("Start from another world or a file")
        for control in (self.profile_button, self.from_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            whole.addWidget(control)
        tools.addWidget(self.whole_tools)
        self.sheets = QWidget()   # the form, or Review import in its place; they slide in it
        sheets = QVBoxLayout(self.sheets)
        sheets.setContentsMargins(0, 0, 0, 0)
        self.form = QWidget()
        form = Column(self.form)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(16)
        self.build_picker()
        if self.list_source is not None:
            form.addWidget(self.mod_picker.source_rows["world"])
        else:
            self.profile_button.hide()
        self.name_part, self.play_part, self.who_part = self.build_name(), self.build_play(), self.build_who()
        for part in (self.name_part, self.play_part, self.who_part, *self.build_mods(), self.build_adjust()):
            form.addWidget(part)
        sheets.addWidget(self.form)
        # Review import (boards P05, P08, P09), in place of the form.
        self.review_page = QWidget()
        self.review_box = QVBoxLayout(self.review_page)
        self.review_box.setContentsMargins(0, 0, 0, 0)
        self.review_page.hide()
        sheets.addWidget(self.review_page)
        layout.addWidget(self.sheets)
        layout.addWidget(self.build_actions())   # until the window docks it under the page (CreateStrip)
        layout.addStretch()
        self.form.setAcceptDrops(True)
        self.form.dragEnterEvent = self.drag_enter
        self.form.dropEvent = self.drop_files
        self.still = QTimer(self)
        self.still.setSingleShot(True)
        self.still.timeout.connect(lambda: self.create_button.setText("Still working…") if self.creating else None)
        self.tiles["The Island"].setChecked(True)
        self.fill_people()
        self.fill_mod_settings()
        self.update_preview()
        self.check()

    # The page ------------------------------------------------------------------------------------
    def build_name(self):
        frame, box = card(spacing=14, margins=(24, 22, 24, 16))
        row = QHBoxLayout()
        row.setSpacing(12)
        self.name_field = QLineEdit()
        self.name_field.setObjectName("bigField")
        self.name_field.setPlaceholderText("Name your world")
        self.name_field.setMaxLength(NAME_LIMIT)
        self.name_field.setAccessibleName("World name")
        self.name_field.textChanged.connect(self.name_changed)
        self.name_field.returnPressed.connect(self.name_field.clearFocus)   # Create world is always a press of its own
        row.addWidget(self.name_field, 1)
        self.counter = label("", "small")
        self.counter.hide()
        row.addWidget(self.counter)
        box.addLayout(row)
        from ..map_tiles import MapPicker, MapTile, map_names
        self.tiles = {}
        self.map_group = QButtonGroup(self)
        for name in map_names():
            tile = MapTile(name)
            tile.toggled.connect(lambda on, n=name: on and self.pick_map(n))
            self.map_group.addButton(tile)
            self.tiles[name] = tile
        self.maps = MapPicker(self.tiles.values(), MAP_NOTE)
        self.map_grid = self.maps.grid
        self.paid_note = OneLine("", "small")   # its line is there anyway, so picking a map moves nothing
        self.paid_note.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.maps.foot.addWidget(self.paid_note, 1)
        box.addWidget(self.maps)
        return frame

    def build_play(self):
        frame, box, _head = part_card("How it plays")
        self.styles = {}
        self.style_group = QButtonGroup(self)
        for key, title, mark in STYLES:
            tile = Tile(title, mark)
            tile.toggled.connect(lambda on, k=key: on and self.pick_style(k))
            tile.clicked.connect(lambda _checked=False, k=key: self.style_clicked(k))
            self.style_group.addButton(tile)
            self.styles[key] = tile
        box.addWidget(TileRow(self.styles.values()))
        # The two settings with a switch of their own here (settings_editor.LEFT_OUT keeps them out of the
        # board): Mod Doctor's Open setting lights the switch's row (build27).
        self.switch_rows = {}
        self.pve = Toggle("PvE")
        self.pve.toggled.connect(lambda on: self.change(pve=bool(on)))
        self.family = Toggle("Steam Family Sharing")
        self.family.setAccessibleName("Steam Family Sharing for the new world")   # not Settings' own switch
        self.family.toggled.connect(lambda on: self.change(family=bool(on)))
        for key, title, words, control in (("serverPVE", PVE_TITLE, PVE_TEXT, self.pve),
                                           ("AllowSharedConnections", FAMILY_TITLE, FAMILY_TEXT,
                                            self.family)):
            control.blockSignals(True)
            control.setChecked(True)
            control.blockSignals(False)
            setting = Row(title, control, words)
            setting.setObjectName("switchRow")
            setting.key = key
            self.switch_rows[key.casefold()] = setting
        box.addWidget(self.switch_rows["serverpve"])
        box.addWidget(self.build_brought())
        self.styles["defaults"].setChecked(True)
        return frame

    def build_picker(self):
        """Steam Workshop mods in load order, with the card that starts a world from a list or a profile."""
        from .mod_picker import ListSource, ModPicker
        try:
            source = ListSource(self.ctx, library=lambda: self.library())
        except Exception:   # noqa: BLE001  no lists then: search and paste still work
            source = None
        self.list_source = source
        self.mod_picker = ModPicker(lists=source, mod_settings=True, details=self.open_mod_details)
        self.mod_picker.client_mods = getattr(self.ctx, "client_mods", None)   # its details know the pictures
        self.mod_picker.linked.connect(self.show_ways)
        self.mod_picker.picking.connect(self.before_pick)
        self.mod_picker.list_used.connect(self.list_picked)
        self.mod_picker.profile_used.connect(self.pc_profile_picked)
        self.mod_picker.remove_asked.connect(self.remove_pick)
        self.mod_picker.manage_asked.connect(self.open_library)
        self.mod_picker.signin_asked.connect(self.sign_in)
        self.mod_picker.import_asked.connect(self.import_from)
        self.mod_picker.settings_asked.connect(self.configure_mod_id)
        self.mod_picker.changed.connect(lambda mods: (self.change(mods=mods), self.show_mods(mods)))

    def show_ways(self):
        """Use a mod list and Use a settings profile, until a list or profile fills that part."""
        if hasattr(self, "settings_ways"):   # both cards are built
            picker = self.mod_picker
            show_if(self.empty_actions, not picker.from_list and not picker.mods_from)
            show_if(self.add_mods_button, not self.draft.mods)
            show_if(self.settings_ways, self.list_source is not None and not picker.settings_from)

    def build_who(self):
        frame, box, _head = part_card("Who can play", WHO_WHY)
        self.who_group = QButtonGroup(self)
        self.solo_card = Tile(SOLO_CHOICE, "Lock")
        self.friends_card = Tile(FRIENDS_CHOICE, "Friends")
        self.crew_card = Tile(CREW_CHOICE, "Shield")
        for who, tile in (("friends", self.friends_card), ("crew", self.crew_card), ("solo", self.solo_card)):
            self.who_group.addButton(tile)
            tile.toggled.connect(lambda on, w=who: on and self.change(who=w))
        box.addWidget(TileRow((self.friends_card, self.crew_card, self.solo_card)))
        self.who_line = label(NO_FRIENDS, "small", wrap=True)
        box.addWidget(self.who_line)
        self.friend_details = QWidget()
        details = QVBoxLayout(self.friend_details)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search friends")
        self.search.setAccessibleName("Search friends")
        self.search.textChanged.connect(self.filter_friends)
        details.addWidget(self.search)
        self.friend_boxes = {}
        self.friend_chips = QWidget()
        from .mods_community import Flow
        self.friend_flow = Flow(self.friend_chips, spacing=10)
        details.addWidget(self.friend_chips)
        box.addWidget(self.friend_details)
        self.crew_details = QWidget()
        details = QVBoxLayout(self.crew_details)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(6)
        self.crew_pick = Select()
        self.crew_pick.setSizeAdjustPolicy(Select.SizeAdjustPolicy.AdjustToContents)   # the crews come later
        self.crew_pick.setMaximumWidth(360)
        self.crew_pick.setAccessibleName("Crew")
        self.crew_pick.currentIndexChanged.connect(self.crew_changed)
        details.addWidget(self.crew_pick, 0, Qt.AlignmentFlag.AlignLeft)
        self.crew_name = QLineEdit()
        self.crew_name.setPlaceholderText("Name your crew")
        self.crew_name.setAccessibleName("Crew name")
        self.crew_name.setMaxLength(40)
        self.crew_name.textChanged.connect(lambda text: self.change(crew_name=text))
        details.addWidget(self.crew_name)
        self.crew_details.hide()
        box.addWidget(self.crew_details)
        self.friends_card.setChecked(True)
        return frame

    def build_mods(self):
        """The Mods card, and Mod settings for the mods that brought some."""
        # build27: Mod Doctor on the mods as they stand here, once there are two to check against each other.
        from ..components import FoldCard
        from .mods_doctor import beta_chip
        self.check_button = button("Check mods", lambda checked=False: self.check_mods(), "secondary", "Sparkle")
        self.check_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.check_beta = beta_chip()
        self.check_row = QWidget()
        check_line = QHBoxLayout(self.check_row)
        check_line.setContentsMargins(0, 10, 0, 0)
        check_line.setSpacing(10)
        check_line.addWidget(self.check_button)
        check_line.addWidget(self.check_beta)
        check_line.addStretch(1)
        self.check_row.hide()
        mods_body = QWidget()
        mods_box = Column(mods_body)
        mods_box.setContentsMargins(0, 0, 0, 0)
        mods_box.setSpacing(0)
        mods_box.addWidget(self.mod_picker)
        mods_box.addWidget(self.check_row)
        self.mods_card = FoldCard("puzzle", "Mods", mods_words(()), rows=[mods_body])
        # The ways to get mods, in the header so they show while it is folded
        self.empty_actions = QWidget()
        ways = QHBoxLayout(self.empty_actions)
        ways.setContentsMargins(0, 8, 0, 2)
        ways.setSpacing(8)
        self.choose_list_button = button(CHOOSE_LIST, lambda _checked=False: self.choose_list("mods"), "secondary", "Menu")
        if self.list_source is None:
            self.choose_list_button.hide()
        self.add_mods_button = button(ADD_MODS, self.add_mods, "secondary", "Plus")
        for control in (self.choose_list_button, self.add_mods_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            ways.addWidget(control)
        ways.addStretch(1)
        self.mods_card.words.addWidget(self.empty_actions)
        if self.list_source is not None:
            self.mods_card.words.addWidget(self.mod_picker.source_rows["mods"])
        # Mod settings from an imported profile (plan M1): one Configure per described mod.
        self.mod_settings_body = QWidget()
        self.mod_settings_box = Column(self.mod_settings_body)
        self.mod_settings_box.setContentsMargins(0, 4, 0, 0)
        self.mod_settings_card = FoldCard("puzzle", "Mod settings", "", rows=[self.mod_settings_body])
        self.mod_settings_card.hide()
        return self.mods_card, self.mod_settings_card

    def build_adjust(self):
        """Every other setting, folded: the same Simple, All and Changed as a world's own page (built the first time
        it opens), after the two that belong to a new world."""
        from ..components import FoldCard
        from .own_admin import AdminSwitch
        self.own_admin = AdminSwitch(self.ctx, lambda on: self.change(game_admin=on))
        self.own_admin.setContentsMargins(16, 4, 16, 8)
        self.adjust_body = QWidget()
        self.adjust_box = Column(self.adjust_body)
        self.adjust_box.setContentsMargins(0, 8, 0, 0)
        self.adjust_box.setSpacing(4)
        self.adjust_box.addWidget(self.switch_rows["allowsharedconnections"])
        self.adjust_box.addWidget(self.own_admin)
        self.editor = None
        self.adjust = FoldCard("gear", ADJUST_TITLE, rows=[self.adjust_body], body_margins=(20, 0, 20, 16))
        self.adjust.toggled.connect(lambda on: on and self.ensure_editor())
        self.settings_ways = QWidget()
        ways = QHBoxLayout(self.settings_ways)
        ways.setContentsMargins(0, 8, 0, 2)
        self.choose_settings_button = button(USE_SETTINGS, lambda _checked=False: self.choose_list("settings"),
                                             "secondary", "Menu")
        self.choose_settings_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        ways.addWidget(self.choose_settings_button)
        ways.addStretch(1)
        self.adjust.words.addWidget(self.settings_ways)
        if self.list_source is not None:
            self.adjust.words.addWidget(self.mod_picker.source_rows["settings"])
        self.show_ways()
        return self.adjust

    def build_actions(self):
        """The bar's content: the map, what is being made (or what is missing), and Create world."""
        self.bar = QWidget()
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        self.thumb = MapThumb(72, 42)
        row.addWidget(self.thumb)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addStretch(1)
        self.sum_name = OneLine("New world", "row-title")
        words.addWidget(self.sum_name)
        self.sum_line = OneLine("", "small")
        words.addWidget(self.sum_line)
        self.problem = label("", "field-error", wrap=True)
        self.problem.hide()
        words.addWidget(self.problem)
        words.addStretch(1)
        row.addLayout(words, 1)
        self.back_button = button("Back", self.go_back, "secondary")   # out of Review import
        self.back_button.hide()
        self.create_button = button("Create world", self.go_on, "primary")
        for control in (self.back_button, self.create_button):
            row.addWidget(control)
        return self.bar

    # Start from another world, a list or a file -----------------------------------------------------
    def open_start_from(self):
        """Another world's settings and mods, or files."""
        from ..popover import PopMenu
        from .friends import menu_caption
        menu = self.from_menu = PopMenu(self.from_button, "startFrom")
        mine = [world for world in self.known_worlds() if world.get("role") in ("owner", None) and world.get("worldId")]
        if mine:
            menu_caption(menu, "Same settings and mods as")
            for world in mine[:8]:
                menu.addAction(str(world.get("name") or "World"), lambda w=world: self.copy_world(w))
            menu.addSeparator()
        menu.addAction("Files or a ZIP…", lambda: self.import_from("files"))
        menu.addAction("A folder…", lambda: self.import_from("folder"))
        menu.open()
        return menu

    def copy_world(self, world):
        """The settings, the mods and their settings of another of the player's worlds, in one step with Undo."""
        from ..ark_profiles import ImportProblem
        from .world_share import world_profile
        name = str(world.get("name") or "that world")
        if self.creating:
            return False

        def got(reply, error, _code=None):
            if self.creating or self.reviewing is not None:
                return
            if error or not isinstance(reply, dict):
                self.ctx.toast(f"Connect couldn’t read {name}", "Try again in a moment.", "error")
                return
            try:
                profile = world_profile(reply, "world", name)
            except ImportProblem as problem:
                self.ctx.toast(f"Connect couldn’t read {name}", str(problem), "error")
                return
            self.pc_profile_picked(profile)

        social = self.social()
        if social is None or not social.call("worlds/get", {"worldId": str(world.get("worldId"))}, got,
                                             "read that world’s settings"):
            got(None, "no answer")
            return False
        return True

    # Profiles (plan M1) -------------------------------------------------------------------------
    def build_brought(self):
        """The end of the step: what an import, a profile or his own changes brought, said in numbers, with Start
        over beside it (build26), and what the host can't take yet. Nothing at all on a fresh step."""
        holder = self.brought_holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.held_line = label("", "small", wrap=True)
        self.held_line.hide()
        column.addWidget(self.held_line)
        self.start_over_row = QWidget()
        over = QHBoxLayout(self.start_over_row)
        over.setContentsMargins(0, 0, 0, 0)
        over.setSpacing(12)
        self.start_over_button = button(START_OVER, self.start_over, "link", "Refresh")
        self.start_over_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.start_over_button.setAccessibleName("Start over: the settings back to game defaults")
        over.addWidget(self.start_over_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.brought_line = label("", "small", wrap=True)
        over.addWidget(self.brought_line, 1)
        self.start_over_row.hide()
        column.addWidget(self.start_over_row)
        return holder

    # Start from one of your lists (build27) -----------------------------------------------------
    def snapshot(self):
        """How it plays as it stands: the draft, and where its mods and settings came from. For an Undo."""
        return SimpleNamespace(draft=self.draft, sources=self.mod_picker.sources(), picked=self.picked,
                               left_out=self.left_out)

    def say_left_out(self):
        """PvE and Steam Family Sharing say so when the profile in use doesn't name them, as its own page does,
        while they stand where every new world has them."""
        from .settings_editor import new_world_value, not_in_profile
        named = bool(self.mod_picker.settings_from)
        for key, on in (("serverPVE", self.draft.pve), ("AllowSharedConnections", self.draft.family)):
            row = self.switch_rows[key.casefold()]
            words = not_in_profile(key) if named and key in self.left_out and on == new_world_value(key) else ""
            if row.detail.text() != (words or row.why_text):
                row.set_detail(words)

    def before_pick(self):
        self.pick_was = self.snapshot()

    def choose_list(self, kind):
        """The world profiles, mod lists or settings profiles ("world", "mods", "settings") to use, in a window over the
        page."""
        self.list_source.start(fresh=True)   # my lists as they are now: one made a minute ago is there
        return self.mod_picker.open_lists(kind)

    def add_mods(self):
        """Add mods, on the empty Mods card: the card opened, ready to type a mod's name."""
        from .settings_editor import reveal
        if not self.mods_card.expanded:
            self.mods_card.set_expanded(True)
        if self.mod_picker.search is not None:
            self.mod_picker.search.field.setFocus()
        QTimer.singleShot(0, self, lambda: reveal(self.mods_card.header, 24))

    def sign_in(self):
        ask = getattr(getattr(self.ctx, "window", None), "request_signin", None)
        if callable(ask):
            ask()

    def list_picked(self, found):
        """A list from the top card: its mods are in already (the picker's); a world or settings profile's
        settings and map go into the draft here, by the same path an import takes."""
        was, self.pick_was = self.pick_was or self.snapshot(), None
        self.mod_picker.own(self.own_mods(was))
        settings = getattr(found, "settings", None)
        if found.kind == "mods" or settings is None:
            # a mod list: the mods changed, the settings stay as they are (a profile without any brings none)
            self.mod_picker.set_settings_source(self.settings_source(was))
            if found.kind != "settings":
                self.say_pick(was, found.name, mods=True)
            return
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
        taken = self.take_settings(replace(profile, mods=tuple(self.draft.mods), map_id=map_now), found.name, was)
        if taken or found.kind == "world":   # refused settings still leave a world profile's mods in
            self.say_pick(was, found.name, mods=found.kind == "world" and bool(found.mods), settings=taken)

    def take_settings(self, profile, name, was):
        """A settings or world profile's settings in place of the ones here (never on top of them: what an
        earlier profile set and this one doesn't goes back to the play style's value). The mods are the caller's:
        the draft's own for a settings profile, the profile's for a world profile. ``was``: the step before the
        pick (snapshot)."""
        before, picked = self.draft, self.picked
        self.draft = replace(self.draft, edits=(), resources=(), sections=(), other=())
        if self.take_profile(profile) is False:
            self.draft, self.picked = before, picked
            self.mod_picker.set_settings_source(self.settings_source(was))
            return False
        self.picked = picked_from(was.draft, self.draft, was.picked)
        self.mod_picker.set_settings_source(name)
        self.left_out = frozenset(("serverPVE", "AllowSharedConnections")) - {key for key, _text in profile.settings}
        self.say_left_out()
        return True

    @staticmethod
    def own_mods(was):
        """The ids of the mods the player had put in himself at ``was``: also in a list picked since, they are his."""
        return {mod[0] for mod in was.draft.mods} - was.sources.brought

    def settings_source(self, was):
        """Whose settings the step has, after a pick that didn't touch them: whose they were at ``was``, while any
        of them are left (a mod that went took its settings along)."""
        return was.sources.settings_from if self.picked.settings or not was.picked.settings else ""

    def pc_profile_picked(self, profile):
        """A profile saved on this PC, from the top card: a mod list gives its mods and leaves the settings, a
        settings profile gives its settings and leaves the mods, a world profile gives both."""
        name = profile.name or "a profile on this PC"
        was = self.snapshot()
        if profile.kind == "mods":
            self.draft = replace(self.draft, mods=tuple(profile.mods))
            self.sync_controls()
            self.mod_picker.set_mods_source(name)
            self.mod_picker.own(self.own_mods(was))
            self.say_pick(was, name, mods=True)
            return True
        world = profile.kind != "settings"
        if not world:
            profile = replace(profile, map_id="")
        world = world and bool(profile.mods)   # one without mods leaves the mods picked here
        if not world:
            profile = replace(profile, mods=tuple(self.draft.mods))
        taken = self.take_settings(profile, name, was)
        if taken:
            if world:
                self.mod_picker.set_mods_source(name)
                self.mod_picker.own(self.own_mods(was))
            self.say_pick(was, name, mods=world, settings=True)
        return taken

    def say_pick(self, was, name, mods=False, settings=False):
        """What a pick put in, and what of the player's own went out for it, with one Undo for all of it."""
        if self.quick is not None:
            return   # the short sheet said where they come from; nothing to undo there
        what = " and ".join(word for word, on in (("mods", mods), ("settings", settings)) if on)
        words = [f"This world uses the {what} from {name}."]
        if mods:
            now = {mod[0] for mod in self.draft.mods}
            lost = len(self.own_mods(was) - now)
            if lost:
                words.append(f"The {f'{lost} mods' if lost > 1 else 'mod'} you had added "
                             f"{'were' if lost > 1 else 'was'} taken out.")
        if settings:
            own = without_pick(was.draft, was.picked)
            if own.edits or own.resources or own.sections or own.other:
                words.append("The settings you had were replaced.")
        self.ctx.toast("Settings changed" if settings else "Mods changed", " ".join(words), "success",
                       ("Undo", lambda: self.undo_to(was)))

    def remove_pick(self, kind="world"):
        """Remove on a source's row: what that list or profile brought goes out, exactly that. ``kind`` "mods": the mods
        it put in, also one turned off or moved since. "settings": its settings, mod settings, resource rows and extra
        lines that still are as it set them; PvE, Family Sharing and the map back to what they were, if it changed
        them. "world": both. Kept: every mod the player added himself (before the pick, after it, or taken out and
        added again) and every value he set or changed. One Undo for all of it."""
        picker = self.mod_picker
        if self.creating or not picker.in_use:
            return False
        was = self.snapshot()
        mods = kind != "settings"
        settings = kind != "mods" or not picker.settings_from   # the last of it: a map it set goes back too
        names = [words.format(name=name) for words, name, on in (
            ("the mods from {name}", (picker.from_list or (0, 0, 0, ""))[3] or (picker.mods_from or ("",))[0], mods),
            ("the settings from {name}", picker.settings_from, settings)) if name and on]
        self.draft = without_pick(self.draft, self.picked if settings else Picked(), picker.brought if mods else ())
        if mods:
            picker.forget_list()
        if settings:
            self.picked = Picked()
            picker.set_settings_source("")
        self.sync_controls()
        words = f"{' and '.join(names)} are out. What you added or changed stays."
        if self.draft.map_name != was.draft.map_name:
            words += f" The map is {self.draft.map_name} again."
        self.ctx.toast("Removed from this world", words[0].upper() + words[1:], "success",
                       ("Undo", lambda: self.undo_to(was)))
        return True

    def look_at_pick(self):
        """After a change: what the player changed is no longer the profile's, and once nothing of its settings
        is left the card stops naming it."""
        had = self.picked
        if had == Picked():
            return
        self.picked = still_picked(had, self.draft)
        if had.settings and not self.picked.settings:
            self.mod_picker.set_settings_source("")

    def open_mod_details(self, mod_id, title=""):
        """A mod row's Details (its button, or a click on the row): the mod's details sheet over this page."""
        from ..mods_api import workshop_id
        from ..workshop_search import WorkshopItem
        from .mod_sheet import open_for
        if workshop_id(mod_id) is None:   # it becomes part of a file name and a web address
            return None
        return open_for(self, WorkshopItem(mod_id, title or ""), self.ctx)

    def configure_mod_id(self, mod_id):
        from .mods_list_settings import Asker, info_for, request_settings, show_note
        info = info_for(mod_id)
        if info is not None and info.fields:
            return self.configure_mod(info)
        if info is not None:   # nothing to set, or only in the game
            return show_note(self, info, [mod[0] for mod in self.draft.mods], self.configure_mod)
        # No form for this mod yet: the sheet that asks for one, the mod already filled in
        from ..mods_api import ModEntry
        title = next((title for number, title, _on in self.draft.mods if number == mod_id), "")
        return request_settings(Asker(self, self.ctx), ModEntry(str(mod_id), title or ""))

    quick = None    # (done(world id), failed(words)) while the short sheet (quick_world) is creating
    quick_problem = ""
    quick_kept = None   # the half-done New world the short sheet's create took the place of (keep_draft)

    def start_from_list(self, full, name=None, map_name=None, who=None, crew_id="", follow=None, game_admin=None):
        """New world with this list (Mods, Use in a world): the list applied and linked, then Name and map.
        ``name``, ``map_name``, ``who``, ``crew_id``, ``follow`` and ``game_admin``: what the short sheet had filled
        in (More options)."""
        if self.creating:
            return False
        self.mod_picker.use_list(full)
        self.mod_picker.set_follow(follow)
        self.prefill(name, map_name, who, crew_id)
        if game_admin is not None:
            self.own_admin.toggle.setChecked(game_admin)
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
        if who == "crew" and crew_id:
            self.crews_seen.add(crew_id)   # picked from the list: once it isn't there any more, it is gone

    def quick_create(self, full, name, map_name, who, crew_id, done, failed, follow=None, game_admin=True):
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
            self.own_admin.toggle.setChecked(game_admin)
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
        self.create_world()
        return True

    def keep_draft(self):
        """A New world left half done, to put back after the short sheet's create: the draft, its step, where
        its mods and settings came from and what was open. None when nothing was filled in."""
        if not self.draft.touched():
            return None
        return SimpleNamespace(
            draft=self.draft, sources=self.mod_picker.sources(), picked=self.picked,
            left_out=self.left_out, mods_open=self.mods_card.expanded, adjust_open=self.adjust.expanded)

    def put_back(self, kept):
        """The half-done New world of ``keep_draft`` again, on a fresh form: every control shown from it."""
        draft = kept.draft
        self.reset()
        self.name_field.setText(draft.name)
        self.crew_name.setText(draft.crew_name)
        choice = {"solo": self.solo_card, "friends": self.friends_card, "crew": self.crew_card}.get(draft.who)
        if choice is not None:
            choice.setChecked(True)
        self.own_admin.toggle.setChecked(draft.game_admin)
        self.draft = draft            # the controls' own handlers wrote parts of it; this is all of it
        self.sync_controls()          # play style, PvE, Family Sharing, mods, map, every setting, mod settings
        self.mod_picker.restore_sources(kept.sources)
        self.draft, self.picked, self.left_out = draft, kept.picked, kept.left_out
        self.say_left_out()
        self.fill_people()            # the friends ticked and the crew picked
        for card_, was_open in ((self.mods_card, kept.mods_open), (self.adjust, kept.adjust_open)):
            if card_.expanded != was_open:
                card_.set_expanded(was_open, animate=False)
        self.update_preview()
        self.check()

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
        by the path every import takes. False when the host would refuse it (said in a dialog)."""
        if self.creating:
            return False
        if self.take_profile(profile) is False:
            return False
        self.mod_picker.forget_list()
        self.picked = Picked()
        self.open_at_start()
        return True

    def open_at_start(self):
        if self.reviewing is not None:
            self.leave_review()
        self.show_part("name")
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

    def import_from(self, kind):
        """Import from a file, on the top card: ``kind`` "files" (a ZIP or INI files) or "folder"."""
        from .mods_import import choose_folder
        from .profiles_view import choose_files
        paths = (choose_folder if kind == "folder" else choose_files)(self.window())
        if paths:
            self.import_paths(paths)

    def import_path(self, path):
        """One file, read at once."""
        self.show_import(read_import([path]))

    def import_paths(self, paths):
        """What was picked or dropped (a ZIP, a folder, INI files together) as one import: read off the UI
        thread, then Review import."""
        from ..background import read_later
        from .mod_picker import READING_IMPORT
        note = getattr(self.mod_picker, "list_problem", None)   # none when the lists couldn't be built
        say = note.set if note is not None else lambda *_words: None
        say("Download", READING_IMPORT)
        turn = self.reading = object()
        self.check()   # the bar says it too: the card with the note may be folded away

        def done(answer):
            if self.reading is not turn:
                return   # New world was left, or something else was picked meanwhile
            self.reading = None
            say("Alert", "")
            self.check()
            if not self.creating and self.reviewing is None:
                self.show_import(answer)

        read_later(self, "new world import", lambda paths=list(paths): read_import(paths), done)

    def show_import(self, answer):
        found, problem = answer
        if problem:
            self.say_problem(problem)
        else:
            self.review(found)

    def open_library(self):
        """Manage profiles on this PC: their files (share, export, delete). Picking one is the top card's."""
        from .profiles_view import LibraryDialog
        library = self.library()
        if library is None:
            return
        from .mods_kinds import share_profile
        toast = getattr(self.ctx, "toast", None) or (lambda *_words: None)
        dialog = LibraryDialog(self.window(), library,
                               share=lambda profile, name: share_profile(self.window(), self.ctx, profile, toast, name))
        dialog.exec()
        if getattr(self, "list_source", None) is not None:
            self.list_source.read_local()   # one may have been deleted

    def review(self, imported):
        """Review import, in place of the form (it fades through). Back returns without a change; Use puts the kept
        groups into the draft, with Undo."""
        from ..components import slide_in
        from .profiles_view import REVIEW_TITLE, ReviewPanel
        if self.reviewing is not None:
            self.reviewing.deleteLater()
        panel = ReviewPanel(imported, draft_profile(self.draft), self.features_available())
        panel.changed.connect(self.check)
        self.review_box.addWidget(panel)
        self.reviewing = panel
        self.form.hide()
        self.whole_tools.hide()
        self.review_page.show()
        self.title.setText(REVIEW_TITLE)
        self.back_button.show()
        self.back_link.setText("New world")
        self.back_link.setAccessibleName("Back to New world")
        self.check()
        self.to_top()
        slide_in(self.sheets, 0)

    def leave_review(self, use=False):
        from ..ark_profiles import apply
        from ..components import slide_in
        panel, self.reviewing = self.reviewing, None
        if panel is None:
            return
        if use:
            self.take_import(apply(panel.current, panel.imported, panel.keep()))
        panel.hide()
        panel.deleteLater()
        self.review_page.hide()
        self.form.show()
        self.whole_tools.show()
        self.title.setText("New world")
        self.back_button.hide()
        self.back_link.setText("Worlds")
        self.back_link.setAccessibleName("Back to Worlds")
        self.check()
        slide_in(self.sheets, 0)

    def to_top(self):
        from ..components import scroll_area_of
        from ..theme import SmoothScroll
        area = scroll_area_of(self)
        if area is not None:
            SmoothScroll.to_top(area)

    def take_import(self, profile):
        """A reviewed import into the draft, with Undo. What it changes is the player's own from then on: Remove
        on the top card leaves it."""
        was = self.snapshot()
        if self.take_profile(profile) is False:
            return False
        have = {mod[0] for mod in was.draft.mods}
        self.mod_picker.own(mod[0] for mod in self.draft.mods if mod[0] not in have)
        now = self.draft
        if (now.edits, now.resources, now.sections, now.other) == (was.draft.edits, was.draft.resources,
                                                                   was.draft.sections, was.draft.other):
            self.mod_picker.set_settings_source(was.sources.settings_from)   # only mods or a map came in
            self.look_at_pick()
        else:
            self.picked = still_picked(Picked(map_name=self.picked.map_name), now)
        self.ctx.toast("Settings imported", "Your world uses them now.", "success",
                       ("Undo", lambda: self.undo_to(was)))
        return True

    def take_profile(self, profile):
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
        self.draft = draft_from_profile(self.draft, profile)
        self.mod_picker.set_settings_source("")   # an import's now; a list's pick names itself right after
        self.sync_controls()
        return True

    def undo_to(self, was):
        """How it plays back to ``was`` (a snapshot, or a draft alone), with the map; the name and who plays are
        as they are now: they aren't this step's."""
        draft = getattr(was, "draft", was)
        self.draft = replace(draft, name=self.draft.name, who=self.draft.who, friends=self.draft.friends,
                             crew_id=self.draft.crew_id, crew_name=self.draft.crew_name)
        self.sync_controls()
        if was is not draft:
            self.mod_picker.restore_sources(was.sources)
            self.picked, self.left_out = was.picked, getattr(was, "left_out", self.left_out)
            self.say_left_out()

    # Back to game defaults (build26) --------------------------------------------------------------
    def start_over(self):
        """Start over: the whole step back to the game's defaults. Clears the play style (Game defaults), PvE
        and Family Sharing, every changed setting, all mod settings, the resource rows and the extra lines. The
        mods, the map and the name stay. One Undo puts it all back."""
        was = self.snapshot()
        if started_over(self.draft) == self.draft:
            return False
        self.draft = started_over(self.draft)
        self.picked = Picked(map_name=self.picked.map_name)
        self.mod_picker.set_settings_source("")
        self.sync_controls()
        self.ctx.toast("Started over", "Settings are back to ARK’s defaults. Your mods stay.", "success", ("Undo", lambda: self.undo_to(was)))
        return True

    def reset_mod_settings(self, info=None):
        """Reset to game default: one mod's settings (``info``), or every mod's. The lines are taken out of the
        draft, so the mod runs on its own defaults. Nothing else changes."""
        before, was = self.draft, self.snapshot()
        if info is None:   # every mod Connect has a form for, in the world or kept aside
            keep = lambda *line: not owners(line)   # noqa: E731
            words = "All mod settings"
        else:   # a line no form knows, in a section two of the world's mods share, isn't only this one's
            from ..mod_descriptor import known_line
            have = {mod_id for mod_id, _title, _on in before.mods} | {info.workshop_id}
            keep = lambda *line: info.workshop_id not in owners(line) or (   # noqa: E731
                not known_line(*line) and owners(line) & have != {info.workshop_id})
            words = info.name
        sections, other = lines_where(before, keep)
        self.draft = replace(before, sections=sections, other=other)
        if self.draft == before:
            return False
        self.look_at_pick()
        self.fill_mod_settings()
        self.update_preview()
        self.ctx.toast(f"{words}: back to game default", "", "success", ("Undo", lambda: self.undo_to(was)))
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
        for control, value in ((self.pve, draft.pve), (self.family, draft.family)):
            blocked = control.blockSignals(True)
            control.setChecked(value)
            control.blockSignals(blocked)
        self.say_left_out()
        blocked = self.mod_picker.blockSignals(True)
        self.mod_picker.set_mods(draft.mods)
        self.mod_picker.blockSignals(blocked)
        self.show_mods(draft.mods)
        tile = self.tiles.get(draft.map_name)
        if tile is not None and not tile.isChecked():
            tile.setChecked(True)   # pick_map follows, with the paid note and the editor's map
        if self.editor is not None:
            from ..ark_catalog import engram_in_other
            self.editor.load(style_settings(draft.style), self.board_edits(), map_id(draft.map_name),
                             engram_in_other(draft.other))
        self.fill_mod_settings()
        self.update_preview()
        self.check()

    def fill_mod_settings(self):
        from ..ark_profiles import GATED, mod_infos
        from ..mod_lines import ModLines
        while self.mod_settings_box.count():
            item = self.mod_settings_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        # Only values that are set, and only for mods that are in the world (build22: "21 values in 5 mods"
        # with no mod chosen were an import's lines, left behind when its mods were taken out)
        live = ModLines.of_parts(*world_lines(self.draft))
        have = {mod_id for mod_id, _title, _on in self.draft.mods}
        shown = [(info, live.count(info)) for info in mod_infos().values() if info.workshop_id in have]
        shown = [(info, count) for info, count in shown if count]
        parked = parked_infos(self.draft)
        held = bool(self.draft.resources or self.draft.sections or self.draft.other)
        self.mod_reset_buttons = {}
        for info, count in shown:
            row = SettingRow(info.name, f"{count} setting" + ("" if count == 1 else "s") +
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
        fields = live.count(*(info for info, _count in shown))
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
        words = "Changed: " + " · ".join(parts)
        differs = bool(parts)
        if differs and self.brought_line.text() != words:
            self.brought_line.setText(words)
        set_shown(self.start_over_row, differs)
        set_shown(self.brought_holder, differs or not self.held_line.isHidden())

    def configure_mod(self, info):
        from ..ark_profiles import with_changes
        from ..mod_lines import ModLines
        from .mod_form import ModFieldsDialog
        dialog = ModFieldsDialog(self.window(), info, ModLines.of_parts(self.draft.sections, self.draft.other),
                                 self.features_available(), mods=[mod[0] for mod in self.draft.mods])
        from .mods_list_settings import Asker, add_request_more
        add_request_more(dialog, Asker(self, self.ctx), info)   # "Request more settings", as on a list's page
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        profile = with_changes(draft_profile(self.draft), dialog.changes())
        self.draft = replace(self.draft, sections=profile.sections, other=profile.other)
        self.look_at_pick()
        self.fill_mod_settings()
        self.update_preview()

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

    def ensure_editor(self):
        if self.editor is None:
            from .settings_board import SettingsEditor
            from ..ark_catalog import engram_in_other, other_with_engram
            self.editor = SettingsEditor(map_id(self.draft.map_name), style_settings(self.draft.style),
                                         self.board_edits(), engram_in_other(self.draft.other), paces=False,
                                         levels=True)
            self.editor.changed.connect(self.board_changed)
            # Engram points per level are Game.ini lines (one per level), kept with the draft's other lines.
            self.editor.engram_changed.connect(
                lambda points: self.change(other=other_with_engram(self.draft.other, points)))
            self.adjust_box.addWidget(self.editor)
            self.editor.show()   # now, in the click: Qt's own later turn for it would fall into the fold
        return self.editor

    def board_edits(self):
        """What the settings board starts with: the draft's changes, and the highest levels its other lines hold."""
        return {**dict(self.draft.edits), **level_lines.in_other(self.draft.other)}

    def board_changed(self, edits):
        levels = {key: edits[key] for key in level_lines.KEYS if key in edits}
        self.change(edits=tuple(sorted((key, value) for key, value in edits.items() if key not in levels)),
                    other=level_lines.other_with(self.draft.other, levels))

    def style_clicked(self, style):
        """A press on the play style that is chosen already. An import leaves Game defaults chosen with its
        settings on top ("Game defaults, adjusted"), so there was nothing to press to get the defaults back
        (build22). Now the press on the chosen card starts that play style again, as picking it does."""
        draft = self.draft
        if style != draft.style or not hasattr(self, "bar"):
            return
        held = style == "defaults" and bool(draft.resources or draft.sections or draft.other)
        if draft.edits or draft.pve != STYLE_PVE.get(style, True) or held:
            was = self.snapshot()
            if not self.pick_style(style):   # it says it itself when it clears what an import or a profile brought
                self.ctx.toast(f"Back to {style_words(style)}", "Your changed settings were cleared.", "success",
                               ("Undo", lambda: self.undo_to(was)))

    def pick_style(self, style):
        """Another starting point: its PvE, its values, no edits. True when it said what it cleared (with Undo)."""
        if not hasattr(self, "bar"):
            self.change(style=style)   # still being built
            return
        self.pve.blockSignals(True)
        self.pve.setChecked(STYLE_PVE.get(style, True))
        self.pve.blockSignals(False)
        before, was, said = self.draft, self.snapshot(), False
        held = bool(before.resources or before.sections or before.other)
        if style == "defaults" and held:
            # Game defaults means the game's defaults: what an import or a profile brought goes too (its mod
            # settings, resource rows and extra lines), said in a message with Undo. Never left behind unseen.
            self.change(style=style, pve=STYLE_PVE.get(style, True), edits=(), resources=(), sections=(), other=())
            self.picked, said = Picked(family=self.picked.family, map_name=self.picked.map_name), True
            self.mod_picker.set_settings_source("")
            self.fill_mod_settings()
            self.ctx.toast("Back to Official", "The imported settings are out. Your mods stay.", "success", ("Undo", lambda: self.undo_to(was)))
        else:
            self.picked = replace(self.picked, pve=None)   # the play style sets PvE now, not the profile
            self.change(style=style, pve=STYLE_PVE.get(style, True), edits=())
            name = was.sources.settings_from
            if name and was.picked.settings and not self.picked.settings:
                said = True
                self.mod_picker.set_settings_source("")
                self.ctx.toast(f"{style_words(style)} chosen", f"The settings from {name} were taken out.",
                               "success", ("Undo", lambda: self.undo_to(was)))
        if self.editor is not None:
            self.editor.restart(style_settings(style), map_id(self.draft.map_name),
                                () if style == "defaults" and held else None,
                                level_lines.in_other(self.draft.other))   # lines, not the play style's
        return said

    # Filling in
    def change(self, **values):
        before = self.draft
        self.draft = replace(self.draft, **values)
        if "mods" in values and (before.sections or before.other) and hasattr(self, "mod_settings_card"):
            self.mods_changed(before)
        self.look_at_pick()
        if hasattr(self, "start_over_row") and values.keys() & {"style", "pve", "family", "edits", "other"}:
            self.show_brought()
        if not hasattr(self, "bar"):
            return   # still being built
        if "who" in values:
            self.show_who()
        self.say_left_out()
        self.update_preview()
        self.check()

    def mods_changed(self, before):
        """A mod taken out of the world takes its settings with it, said in a message with Undo (which puts the
        mod and its settings back). A mod that came in may bring settings that were kept aside for it."""
        from ..ark_profiles import mod_infos
        from ..mod_lines import ModLines
        now = {mod_id for mod_id, _title, _on in self.draft.mods}
        gone = [mod_id for mod_id, _title, _on in before.mods if mod_id not in now]
        after = without_mods_lines(self.draft, gone) if gone else self.draft
        if after != self.draft:
            had, has = (ModLines.of_parts(draft.sections, draft.other) for draft in (self.draft, after))
            names = [info.name for info in mod_infos().values()
                     if info.workshop_id in gone and had.count(info) > has.count(info)]
            was = SimpleNamespace(draft=before, sources=self.mod_picker.sources(), picked=self.picked)
            self.draft = after
            if self.pick_was is None:   # a pick that replaced the mods says it itself, with one Undo for all
                self.ctx.toast("Mod settings removed", ", ".join(names) + ": the settings went with the mod.",
                               "info", ("Undo", lambda: self.undo_to(was)))
        self.fill_mod_settings()

    def name_changed(self, text):
        self.counter.setText(f"{len(text)} / {NAME_LIMIT}")
        show_if(self.counter, len(text) >= COUNTER_FROM)
        self.change(name=text)

    def pick_map(self, name):
        self.paid_note.setText(PAID_NOTE if self.tiles[name].chip == "Paid expansion" else "")
        self.change(map_name=name)
        if getattr(self, "editor", None) is not None:   # Ragnarok-only settings come and go, edits stay
            self.editor.set_map(map_id(name))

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
        found = [chip for chip in self.friend_boxes.values() if not needle or needle in chip.label.casefold()]
        while self.friend_flow.count():
            self.friend_flow.takeAt(0)
        for chip in self.friend_boxes.values():
            chip.setVisible(chip in found)
            if chip in found:
                self.friend_flow.addWidget(chip)
        self.friend_chips.updateGeometry()

    @in_one_frame
    def show_who(self):
        """Only the chosen way shows its own controls (friends to pick, a crew), so nothing else looks set."""
        who = self.draft.who
        self.friend_details.setVisible(who == "friends" and bool(self.friend_boxes))
        self.crew_details.setVisible(who == "crew")
        self.who_line.setVisible(who == "friends" and not self.friend_boxes)

    def crew_changed(self, index):
        crew_id = self.crew_pick.itemData(index) or ""
        self.change(crew_id=crew_id)

    def update_preview(self):
        """The bar says what is being made."""
        self.thumb.set_map(self.draft.map_name)
        self.sum_name.setText(clean_name(self.draft.name) or "New world")
        self.sum_line.setText(draft_line(self.draft, crews_of(self.ctx)))
        self.show_who()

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
        """What keeps Create world greyed, or ""."""
        if self.reading is not None:
            from .mod_picker import READING_IMPORT
            return READING_IMPORT
        problem = name_problem(self.draft.name, self.taken_names())
        if problem:
            return problem
        if appears_offline(self.ctx):
            return OFFLINE_SHORT
        if self.draft.who == "crew" and not self.draft.crew_id and not clean_name(self.draft.crew_name):
            return CREW_MISSING
        return ""

    def check(self):
        if self.creating:
            return
        if self.reviewing is not None:
            self.create_button.setText(self.reviewing.use_text())
            self.create_button.setEnabled(bool(self.reviewing.keep()))
            self.say("")
            return
        problem = self.problem_now()
        offline = problem == OFFLINE_SHORT   # the one thing Connect can put right itself, so the button does
        self.create_button.setText("Go online" if offline else "Create world")
        self.create_button.setEnabled(offline or not problem)
        self.say(problem)

    def say(self, problem):
        """What is missing or wrong takes the place of the line that says what is being made. Only a mistake is red."""
        self.problem.setText(problem)
        role = "small" if problem in (NAME_MISSING, CREW_MISSING, OFFLINE_SHORT) or self.reading is not None \
            else "field-error"
        if self.problem.property("role") != role:
            self.problem.setProperty("role", role)
            self.problem.style().unpolish(self.problem)
            self.problem.style().polish(self.problem)
        show_if(self.problem, bool(problem))
        show_if(self.sum_line, not problem)

    # Moving
    def show_part(self, part):
        """Bring a part of the page (PARTS) into view."""
        from .settings_editor import reveal
        if self.reviewing is not None:
            self.leave_review()
        if part == "name":
            self.to_top()
            self.name_field.setFocus()
            return
        frame = {"play": self.play_part, "who": self.who_part, "mods": self.mods_card, "settings": self.adjust}[part]
        reveal(frame, 24)

    def go_on(self):
        """The bar's button: Create world, Go online first, or what Review import keeps."""
        if self.reviewing is not None:
            if self.reviewing.keep():
                self.leave_review(use=True)
            return
        if self.creating:
            return
        crew = self.draft.crew_id
        self.fill_people()
        if self.draft.who == "crew" and self.draft.crew_id != crew:
            self.show_part("who")   # the crew was deleted, or left, meanwhile: another one is never taken unseen
            self.check()
            return
        problem = self.problem_now()
        if problem == OFFLINE_SHORT:
            self.create_button.setEnabled(False)
            self.come_online()
        elif not problem:
            self.create_world()

    def back_one(self):
        """The mouse's back button: out of Review import or a search, else off the page (asking first when something was
        filled in)."""
        if self.creating:
            return True
        editor = self.editor
        if self.reviewing is None and editor is not None and editor.isVisible():
            step = editor.back_one()
            if step:
                return step
        self.go_back()
        return True

    def go_back(self):
        """‹, Esc, Back: out of Review import, else off the page (asking first when something was filled in)."""
        if self.creating:
            return
        if self.reviewing is not None:
            self.leave_review()
            return
        if self.draft.touched():
            dialog = Dialog(self.window(), "Discard this new world?", "", confirm="Discard",
                            cancel="Keep editing", destructive=True)
            if dialog.exec() != Dialog.DialogCode.Accepted:
                return
        self.reset()
        go_up(self.ctx, WORLDS)

    def keyPressEvent(self, event):   # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            editor = self.editor
            if editor is not None and editor.isVisible() and editor.back_one():
                return
            self.go_back()
            return
        super().keyPressEvent(event)

    def reset(self):
        self.draft = Draft()
        self.reading = None
        self.picked, self.pick_was = Picked(), None
        self.mod_picker.forget_list()
        self.mod_picker.set_settings_source("")
        self.name_field.clear()
        self.tiles["The Island"].setChecked(True)
        self.styles["defaults"].setChecked(True)
        if self.editor is not None:
            self.editor.restart({}, map_id("The Island"), engram=())
        if self.adjust.expanded:
            self.adjust.set_expanded(False, animate=False)
        self.mod_picker.set_mods(())
        if self.mods_card.expanded:
            self.mods_card.set_expanded(False, animate=False)
        self.pve.setChecked(True)
        self.family.setChecked(True)
        self.friends_card.setChecked(True)
        self.crew_name.clear()
        self.own_admin.toggle.setChecked(True)
        self.draft = Draft()
        self.show_ways()
        self.maps.set_open(False, animate=False)
        self.fill_mod_settings()
        self.update_preview()
        self.check()

    def show_settings(self, keys=()):
        """Mod Doctor's Open setting for a world being made (build27): what ``keys`` name, lit for a moment and
        scrolled to. PvE and Steam Family Sharing are their switches' rows; any other
        setting is in Every setting, opened for it (settings_editor.SettingsEditor.highlight_settings, which
        says so when it doesn't have one). Nothing in the draft changes. Returns the keys it lit; None while the
        world is being created or an import is under review."""
        if self.creating or self.reviewing is not None:
            return None
        from .settings_editor import HIGHLIGHT_MS, light, reveal
        rows, rest = [], []
        for key in keys:
            row = self.switch_rows.get(key.casefold()) if isinstance(key, str) else None
            if row is None:
                rest.append(key)
            elif row not in rows:
                rows.append(row)
        lit = tuple(row.key for row in rows)
        if rest or not rows or self.switch_rows["allowsharedconnections"] in rows:   # PvE alone needs no fold
            if not self.adjust.expanded:
                self.adjust.set_expanded(True, animate=False)
            if rest or not rows:
                lit += tuple(self.ensure_editor().highlight_settings(tuple(rest)))
        for row in self.switch_rows.values():
            light(row, row in rows)
        if rows:   # after the editor's own scroll: the switch is what the finding named first or only
            QTimer.singleShot(0, self, lambda: reveal(rows[0]))
            QTimer.singleShot(HIGHLIGHT_MS, self, lambda: [light(row, False) for row in rows])
        return lit

    def show_mods(self, mods):
        """The Mods card for ``mods``: its summary, the two ways to get some while there are none, and Check mods
        once there are two."""
        self.mods_card.set_summary(mods_words(mods))
        self.show_ways()
        show_if(self.check_row, len(mods) >= 2)

    def check_mods(self):
        """Check mods: Mod Doctor over this page, on the mods as they stand in the step, with the world's
        settings as they would be sent. A fix changes the step's mods; Open setting comes back here."""
        from . import mods_doctor
        if self.creating or len(self.mod_picker.value()) < 2:
            return None
        api = mods_doctor.api_for(self.ctx)
        if api is None:
            self.ctx.toast("Mod Doctor isn’t ready yet", mods_doctor.NOT_LIVE)
            return None
        dialog = mods_doctor.DoctorDialog(self.window(), NewWorldSubject(self), api,
                                          lambda title, body="": self.ctx.toast(title, body))
        dialog.exec()
        return dialog

    def start(self):
        """From New world: a draft left half done is continued, else a fresh one, ready for its name."""
        if self.creating or self.reviewing is not None:
            return
        self.fill_people()
        if not self.draft.touched():
            self.show_part("name")

    def refresh(self):
        self.fill_people()
        self.check()

    def fill_people(self):
        """The friends and crews there are now. Drawn again only when they changed."""
        friends = sorted(friends_of(self.ctx), key=lambda p: p.label.casefold())
        shown = tuple((person.user_id, person.label) for person in friends)
        if shown != self.__dict__.get("friends_shown"):
            self.friends_shown = shown
            for chip in self.friend_boxes.values():
                self.friend_flow.removeWidget(chip)
                chip.hide()
                chip.deleteLater()
            self.friend_boxes = {}
            for person in friends:
                chip = FriendChip(person)
                chip.setParent(self.friend_chips)
                chip.toggled.connect(lambda on, uid=person.user_id: self.toggle_friend(uid, on))
                self.friend_boxes[person.user_id] = chip
            self.search.setVisible(len(friends) > SEARCH_FROM)
            self.filter_friends(self.search.text())
        for user_id, chip in self.friend_boxes.items():
            blocked = chip.blockSignals(True)
            chip.setChecked(user_id in self.draft.friends)
            chip.blockSignals(blocked)
            chip.update()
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
        known = {crew.crew_id for crew in crews}
        # Deleted, or left, meanwhile. A crew just made here isn't in the list yet, and is no reason for a second one.
        gone = self.draft.crew_id in self.crews_seen - known \
            and getattr(getattr(self.ctx, "social", None), "crews_whole", True) is not False
        self.crews_seen |= known
        if gone or crews and not self.draft.crew_id:
            self.draft = replace(self.draft, crew_id=crews[chosen].crew_id if crews else "")
        self.update_preview()

    def come_online(self):
        from .web_worlds import go_online
        go_online(self.ctx)
        self.look_online(ONLINE_LOOKS)

    def look_online(self, left):
        """The button is Create world as soon as this PC is online; Go online again when it couldn't."""
        if left and appears_offline(self.ctx):
            QTimer.singleShot(500, self, lambda: self.look_online(left - 1))
        else:
            self.check()

    # Creating
    def social(self):
        return getattr(self.ctx, "social", None)

    def lock(self, on):
        self.creating = on
        self.form.setEnabled(not on)
        self.whole_tools.setEnabled(not on)
        self.back_link.setEnabled(not on)
        if on:
            self.create_button.setText("Creating…")
            self.create_button.setEnabled(False)
            self.still.start(STILL_WORKING_MS)
        else:
            self.still.stop()
            self.check()

    def fail(self, error):
        self.lock(False)
        words = error or "The world wasn’t created. Try again."
        self.say(words)
        quick, self.quick = self.quick, None
        if quick is not None:
            self.restore_kept()   # the short sheet says why; a New world left half done is back as it was
            quick[1](words)

    def create_world(self):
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
                self.link_list(new[0].get("worldId"))   # it was made: linked to its list like any other
                self.done(new[0].get("worldId"))
            elif retried:
                self.fail("Sharever didn’t answer. Try again in a moment.")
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
        self.own_admin.created(world_id, self.draft.game_admin)
        missing = left_out_words(draft_settings(self.draft)[1])
        quick, self.quick = self.quick, None
        if quick is not None:
            quick[0](world_id)   # the sheet closes; the world opens below as from the full flow
        self.creating = False
        self.still.stop()
        self.whole_tools.setEnabled(True)
        self.form.setEnabled(True)   # as lock(False): the page stayed grey, no second world until a restart
        self.back_link.setEnabled(True)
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
