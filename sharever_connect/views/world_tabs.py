"""The world page's Settings, Mods and People tabs, read only for now (Worlds plan rev35, step 1).

Each tab shows what this PC knows about the world and says plainly that changing it from Connect isn't there
yet. Settings reads the world's own INI files on this PC (the copy Connect keeps for it); nothing here writes.
The pure parts (``ini_values``, ``quick_rows``, ``facts_for``, ``people_rows``) are tested without widgets.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import world_state
from ..ark_catalog import catalog, same_value, shown_value
from ..components import OneLine, button, card, divider, label
from ..world_truth import NOT_KNOWN
from .parts import TabHead

MULTIPLIER = ("Multiplier", "Scale")
SETTINGS_READ_ONLY = "You can’t change settings from Connect yet. These are the values on this PC."
NOT_READ = "Connect hasn’t read this world from Sharever yet. You can change it here as soon as it has."
GONE = "This world was deleted on Sharever. Its saves stay on this PC, but it can’t be changed any more."
SETTINGS_UNKNOWN = "This PC hasn’t hosted this world yet. Its settings show up after the first start here."
MODS_READ_ONLY = "Mods can’t be changed from Connect yet."
PEOPLE_READ_ONLY = "Invites and roles can’t be changed from Connect yet."
LOCAL_PEOPLE = ("This world is only on this PC, so nobody can be invited to it.")
ROLES = {"owner": "Owner", "admin": "Can kick and ban", "player": "Player", "viewer": "Viewer"}


# Pure ------------------------------------------------------------------------------------------------
def ini_values(text):
    """{(section, key)} -> value from an INI text, both names case-folded; the first line of a key wins."""
    found, section = {}, ""
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().casefold()
        elif "=" in line:
            key, value = line.split("=", 1)
            found.setdefault((section, key.strip().casefold()), value.strip())
    return found


def _shown(setting, value):
    from ..setting_ranges import is_multiplier
    try:
        return shown_value(value, setting.type, multiplier=setting.key.endswith(MULTIPLIER) or is_multiplier(setting))
    except (TypeError, ValueError):
        return str(value)


def setting_value(setting, texts):
    """(shown value, changed from the game's default) for ``setting`` from ``texts`` ({file name: INI text or
    None}), or None when that file isn't readable here. A missing line is the game's default, as ARK runs it."""
    text = texts.get(setting.file)
    if text is None:
        return None
    raw = ini_values(text).get((setting.section.casefold(), setting.key.casefold()))
    value = raw if raw is not None else setting.default
    if value is None:
        return None
    return _shown(setting, value), raw is not None and not same_value(raw, setting.default, setting.type)


def quick_rows(texts, shipped=None):
    """The Settings tab's parts: [(part, [(label, value, changed, "Game default: …")])]."""
    shipped = shipped or catalog()
    parts = []
    for part, settings in shipped.quick_parts():
        rows = []
        for setting in settings:
            got = setting_value(setting, texts)
            default = setting.default
            default = f"Game default: {_shown(setting, default)}" if default is not None else ""
            rows.append((setting.label, got[0] if got else "Not on this PC", bool(got and got[1]), default))
        parts.append((part, rows))
    return parts


LOCAL_STATUS = (("needs attention", "needs_attention"), ("attention", "needs_attention"), ("stopping", "stopping"),
                ("starting", "starting"), ("getting ready", "starting"), ("running", "running"),
                ("saving", "running"),   # a save while it runs: still running, not "Ready"
                ("hosting", "running"), ("live", "running"))


def facts_for(source, word=""):
    """world_state.Facts for a Worlds card's source: ("web", summary) or ("local", World) with its status
    word ("" when it isn't the world on this PC)."""
    kind, world = source
    if kind == "web":
        return world_state.facts_from_web(world)
    lowered = (word or "").casefold()
    status = next((name for words, name in LOCAL_STATUS if words in lowered), "stopped")
    return world_state.Facts(status=status, host_here=True)


def people_rows(source):
    """[(name, value)] for the People tab: only what Connect knows."""
    kind, world = source
    if kind != "web":
        return []
    role = world.get("role") or ""
    rows = [("Owner", "You" if role == "owner" else world.get("ownerName") or ""),
            ("Your role", ROLES.get(role, "")),
            ("Crew", world.get("crewName") or "")]
    if world.get("status") in ("running", "live") and world.get("hostName"):
        rows.append(("Host", world_state.pc_words(world["hostName"])))
    players, limit = world.get("players"), world.get("maxPlayers")
    if isinstance(players, int) and not isinstance(players, bool):
        rows.append(("Playing now", f"{players} of {limit}" if isinstance(limit, int) else str(players)))
    return [(name, value) for name, value in rows if value]


def mod_rows(source, prepared):
    """[(position, name, "Workshop item …")]: the world's mods in load order. ``prepared`` is [(id, name or
    None)] this PC prepared for it; a web world's own list (modIds) is used where this PC has none."""
    ids = [number for number, _name in prepared]
    names = dict(prepared)
    if not ids and source[0] == "web":
        ids = [str(item) for item in (source[1].get("modIds") or []) if str(item).isdigit()]
    return [(index + 1, names.get(number) or f"Mod {number}", f"Workshop item {number}")
            for index, number in enumerate(ids)]


# Widgets ---------------------------------------------------------------------------------------------
def _note(layout, text):
    note = label(text, "small", wrap=True)
    note.setObjectName("readOnlyNote")
    layout.addWidget(note)


def _pair(name, value, small=""):
    row = QHBoxLayout()
    row.setSpacing(16)
    words = QVBoxLayout()
    words.setSpacing(2)
    words.addWidget(label(name, "row-title"))
    if small:
        words.addWidget(label(small, "small"))
    row.addLayout(words, 1)
    shown = label(value, "fact-value")
    shown.setAccessibleName(f"{name}: {value}")
    row.addWidget(shown, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return row


def fill_settings(layout, texts, why="", password=lambda **_look: None, respawn=None):
    """``texts``: {file name: text or None}; all None when the world's files aren't here. ``why``: why a
    sharever.app world can't be changed right now. ``password(**look)`` and ``respawn()`` make the rows of what belongs
    to its server on this PC, as for WorldSettingsTab."""
    known = any(text is not None for text in texts.values())
    layout.addWidget(TabHead("Settings", "" if why or not known else SETTINGS_READ_ONLY))
    if why or not known:
        _note(layout, why or SETTINGS_UNKNOWN)
    row, place = password(picture=34, margins=(20, 12, 20, 12)), respawn() if respawn is not None else None
    server = [part for part in (row, place) if part is not None]
    if row is not None or (place is not None and place.rows is not None):
        frame, body = card(spacing=0, margins=(0, 0, 0, 4))
        body.addWidget(_heading("Server"))
        for part in server:
            body.addWidget(part)
        layout.addWidget(frame)
    for part, rows in quick_rows(texts) if known else ():
        frame, body = card(spacing=0, margins=(0, 0, 0, 6))
        body.addWidget(_heading(part))
        for index, (name, value, changed, default) in enumerate(rows):
            if index:
                body.addWidget(divider())
            body.addWidget(_setting(name, value, default if changed else ""))
        layout.addWidget(frame)


def _heading(words):
    head = label(words, "row-heading")
    head.setContentsMargins(20, 16, 20, 6)
    return head


def _setting(name, value, default):
    """One line: the setting, what ARK itself would have when that is something else, and its value."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(20, 11, 20, 11)
    row.setSpacing(16)
    row.addWidget(OneLine(name, "row-title"), 1)
    if default:
        row.addWidget(label(default, "small"))
    shown = label(value, "fact-value")
    shown.setAccessibleName(f"{name}: {value}")
    row.addWidget(shown)
    return box


def fill_mods(layout, rows, count=0, why=""):
    """``count``: how many mods the world has, None when that isn't known."""
    frame, body = card(spacing=12, margins=(24, 20, 24, 20))
    if rows:
        body.addWidget(label(f"{len(rows)} mod" + ("" if len(rows) == 1 else "s") + ", in load order",
                             "card-title"))
        for index, (position, name, small) in enumerate(rows):
            if index:
                body.addWidget(divider())
            body.addLayout(_pair(name, str(position), small))
    elif count:
        body.addWidget(label(f"{count} mod" + ("" if count == 1 else "s"), "card-title"))
        body.addWidget(label("Their names show here once this PC has got the world ready.", "small", wrap=True))
    elif count is None:
        body.addWidget(label(NOT_KNOWN, "card-title"))
        body.addWidget(label("This world’s mods show here once Sharever answers.", "small", wrap=True))
    else:
        body.addWidget(label("No mods", "card-title"))
        body.addWidget(label("Plain ARK, no mods.", "small", wrap=True))
    layout.addWidget(frame)
    _note(layout, why or MODS_READ_ONLY)


def fill_people(layout, source, open_web=None, new_world=None, why=""):
    """``new_world``: on a world only on this PC, the card's real next step (build18, the owner: the text alone
    left nothing to click)."""
    if why:
        _note(layout, why)
        return
    rows = people_rows(source)
    if not rows and new_world is not None:
        from .world_people import local_people
        local_people(layout, new_world)
        return
    frame, body = card(spacing=12, margins=(24, 20, 24, 20))
    if not rows:
        body.addWidget(label(LOCAL_PEOPLE, "small", wrap=True))
    for index, (name, value) in enumerate(rows):
        if index:
            body.addWidget(divider())
        body.addLayout(_pair(name, value))
    layout.addWidget(frame)
    if source[0] == "web":
        _note(layout, PEOPLE_READ_ONLY)
        # build13 (the owner): no link out to sharever.app; inviting comes with the People tab (world editing).
