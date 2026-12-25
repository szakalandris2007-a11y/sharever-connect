"""Small parts the Mods page's screens share (Mods 0.5.0, part A): the words for a list (its kind, who sees it,
its badge), a calm empty or error state, a share code drawn as ten boxes, a pickable choice row, and the
difference between two versions of a list.

Everything here draws with the app's own design system (components, theme): no board pixels, no colours of its
own beyond the theme's tokens."""

import re

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QVBoxLayout,
                               QWidget)

from ..ark_studio_config import ENGRAM_REFUSED
from ..components import MONO_FAMILY, Dot, IconTile, button, hint, icon, label, set_shown
from ..painting import ends_painters

KIND_ICONS = {"mods": "Puzzle", "settings": "Settings", "world": "Worlds"}
KIND_WORDS = {"mods": "Mod list", "settings": "Settings profile", "world": "World profile"}
# Who sees a list: its words, the icon beside them and the pill's tone.
# build26: what each kind holds, in one grey line (Community's kind tabs, New list's "What it holds")
KIND_HELP = {"mods": "Mod list: just the mods, in load order.",
             "world": "World profile: mods, settings and map for a whole world.",
             "settings": "Settings profile: game settings only, no mods."}

VISIBILITY = {"private": ("Private", "Lock", "neutral"), "friends": ("Friends", "Users", "neutral"),
              "link": ("Shared by code", "Link", "neutral"), "public": ("In Community", "Globe", "neutral")}


def plural(count, word, many=None):
    return f"{count} {word if count == 1 else many or word + 's'}"


def set_tab_words(strip, key, text, dot=False):
    """A tab's words on ``strip`` (theme.TabStrip), and (``dot``) the app's small red dot after them: something
    changed there. The dot's meaning goes into the tab's accessible name, by whoever calls this."""
    tab = strip.tabs[key]
    if tab.text() == text and bool(getattr(tab, "dot", None) and not tab.dot.isHidden()) == dot:
        return
    bold = QFont(tab.font())
    bold.setWeight(QFont.Weight.DemiBold)   # the chosen tab is 600: room for it (as on Friends)
    tab.setText(text)
    if dot and getattr(tab, "dot", None) is None:
        row = QHBoxLayout(tab)
        row.setContentsMargins(0, 0, 10, 0)
        row.addStretch()
        tab.dot = Dot("accent", 7)
        row.addWidget(tab.dot, 0, Qt.AlignmentFlag.AlignVCenter)
    if getattr(tab, "dot", None) is not None:
        set_shown(tab.dot, dot)
    room = 16 if dot else 0   # the dot sits in the tab's right padding, after the centred words
    tab.setMinimumWidth(round(QFontMetricsF(bold).horizontalAdvance(text)) + 2 * 14 + 2 + room)
    strip.follow()


def ordinal(number):
    """1st, 2nd, 3rd, 4th … 11th, 12th, 13th … 21st."""
    if 10 <= number % 100 <= 20:
        return f"{number}th"
    return f"{number}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th') }"


def when(stamp, now=None, clock=False):
    """A server time ("2026-12-21T14:02:00Z") or a Unix time as a person says it: "today 14:02", "2 Dec",
    "2 Dec 2025" for another year; "" when it can't be read. ``clock``: another day of this year with its time
    too ("2 Dec 18:02": History's rows)."""
    from datetime import datetime, timezone
    try:
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
            moment = datetime.fromtimestamp(stamp, timezone.utc)
        else:
            moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return ""
    moment = moment.astimezone()
    now = (now or datetime.now(timezone.utc)).astimezone()
    if moment.date() == now.date():
        return f"today {moment:%H:%M}"
    from ..words import short_day
    day = short_day(moment)
    if clock and moment.year == now.year:
        return f"{day} {moment:%H:%M}"
    return day if moment.year == now.year else f"{day} {moment.year}"


class RowClick(QObject):
    """A click anywhere on a mod's row opens its Details (quick26): one helper for every place that lists mods.

    Only a click that reaches the row itself counts: its words, its picture, its empty room. The row's own
    controls (a switch, Up, Down, Remove, Mod settings, Details, Try again, the drag handle) take their own
    presses and never pass them on, so they keep doing only their own job. A press that moves as far as a drag
    (QApplication.startDragDistance) or ends off the row opens nothing. While the pointer is over the row a calm
    light lies behind it (a child kept under the others: no re-layout and no style change of the row)."""

    def __init__(self, row, action):
        super().__init__(row)
        self.row, self.action = row, action
        self.press = None
        row.setCursor(Qt.CursorShape.PointingHandCursor)
        self.wash = QWidget(row)
        self.wash.setObjectName("rowHover")
        self.wash.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.wash.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.wash.setStyleSheet("QWidget#rowHover { background: rgba(255, 255, 255, 0.05); border-radius: 10px; }")
        self.wash.lower()
        self.wash.hide()
        row.installEventFilter(self)

    @property
    def hovered(self):
        return not self.wash.isHidden()

    def eventFilter(self, watched, event):   # noqa: N802
        if watched is not self.row:
            return False
        kind = event.type()
        if kind == QEvent.Type.Enter:
            self.wash.setGeometry(self.row.rect())
            self.wash.lower()
            self.wash.show()
        elif kind in (QEvent.Type.Leave, QEvent.Type.Hide):
            self.wash.hide()
        elif kind == QEvent.Type.Resize and self.hovered:
            self.wash.setGeometry(self.row.rect())
        elif kind == QEvent.Type.MouseButtonPress:
            self.press = event.globalPosition() if event.button() == Qt.MouseButton.LeftButton else None
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            press, self.press = self.press, None
            if press is not None:
                from PySide6.QtWidgets import QApplication
                moved = (event.globalPosition() - press).manhattanLength()
                inside = self.row.rect().contains(self.row.mapFromGlobal(event.globalPosition().toPoint()))
                if moved < QApplication.startDragDistance() and inside and self.row.isEnabled():
                    self.action()
        return False


NO_LONGER_ON_STEAM = ("No longer on Steam", "Alert")   # a mod's words and icon when its ModEntry.unavailable is True


def mod_name(entry):
    """A list entry's name; an entry saved without one has the name Connect read for it this run, else says
    which Workshop item it is."""
    from ..workshop_search import known_title
    return entry.label.strip() or known_title(entry.id) or f"Mod {entry.id}"


def no_longer_shared(item):
    """A followed list its owner made private again, or deleted: the follower keeps the last version they saw."""
    return getattr(item, "gone", False) or (item.following and not item.mine and item.visibility == "private")


def size_part(item, parts=()):
    """A list's total size for its line ("7.1 GB") when sharever.app knows it; "Empty" for 0 unless the line says
    so already ("0 mods"), and never for a settings profile; "" when unknown or not sent."""
    size = getattr(item, "size_bytes", None)
    if type(size) is not int or size < 0:
        return ""
    if size > 0:
        from ..workshop_search import shown_size
        return shown_size(size)
    # 0 with mods in the list means the server doesn't know their sizes yet, not that the list is empty
    if item.kind == "settings" or "0 mods" in parts or (getattr(item, "mod_count", 0) or 0) > 0:
        return ""
    return "Empty"


def bytes_words(size):
    """"6.3 GB" for a size in bytes; "" when it isn't known (None or 0)."""
    from ..workshop_search import shown_size
    return shown_size(size) if isinstance(size, int) and not isinstance(size, bool) and size > 0 else ""


def used_words(worlds):
    """"used in Ragnarok Trio" or "used in 2 worlds" from [(world id, name or None, revision, sync)]."""
    if not worlds:
        return ""
    if len(worlds) == 1 and worlds[0][1]:
        return f"used in {worlds[0][1]}"
    return f"used in {plural(len(worlds), 'world')}"


class FactsLine(QLabel):
    """A small wrapping line of facts joined by " · " where a separator never ends or starts a line: the facts are
    laid out item by item at the label's width, and the dot is drawn only between two items on the same line
    (22 Dec, shot 04: first "used in Ragnarok Trio ·" with "revision 3" alone below, then "· revision 3" starting
    a line). Inside a line each dot is held to the item after it by a no-break space. ``text()`` gives the words
    as set."""

    SEPARATOR = " · "

    def __init__(self, text="", role="small"):
        super().__init__()
        self.setProperty("role", role)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.words = ""
        self.laid_for = None
        self.setText(text)

    def setText(self, text):   # noqa: N802
        self.words = text or ""
        self.laid_for = None
        self.lay_out()

    def text(self):
        return self.words

    def extra(self):
        """The label's width beyond its words' (frame, margins, padding)."""
        return self.width() - self.contentsRect().width()

    def shown_text(self, room=None):
        """The facts as shown in ``room`` px of words (the label's own by default): items packed line by line,
        a dot only between items of one line."""
        if room is None:
            room = self.contentsRect().width() if self.width() > 1 else 0
        items = [item for item in self.words.split(self.SEPARATOR) if item]
        joiner = self.SEPARATOR.rstrip() + "\u00a0"
        if room <= 0:
            return joiner.join(items)
        metrics, lines, line = self.fontMetrics(), [], ""
        for item in items:
            joined = f"{line} ·\u00a0{item}" if line else item
            if line and metrics.horizontalAdvance(joined) > room:
                lines.append(line)
                line = item
            else:
                line = joined
        if line:
            lines.append(line)
        return "\n".join(lines)

    def lay_out(self):
        room = self.contentsRect().width() if self.width() > 1 else 0
        if (room, self.words) != self.laid_for:
            self.laid_for = (room, self.words)
            shown = self.shown_text(room)
            if QLabel.text(self) != shown:
                super().setText(shown)

    def heightForWidth(self, width):   # noqa: N802
        room = max(1, width - self.extra())
        flags = int(Qt.TextFlag.TextWordWrap)
        need = self.fontMetrics().boundingRect(QRect(0, 0, room, 100_000), flags, self.shown_text(room)).height()
        return need + self.height() - self.contentsRect().height()

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.lay_out()

    def changeEvent(self, event):   # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.laid_for = None
            self.lay_out()


def list_line(item, mods=None, used=()):
    """"Mod list by Bence · 11 mods · 6.3 GB · saved today 11:59"; the owner only when it isn't you. A followed
    list with a new version says so ("a newer version is available"); your own list its followers and, from
    ``used``, the worlds that use it (board M03). The size only when sharever.app sent one. The list's version
    number is never shown."""
    kind = KIND_WORDS.get(item.kind, "List")
    parts = [f"{kind} by {item.owner}" if item.owner and not item.mine else kind]
    count = item.mod_count if mods is None else len(mods)
    if item.kind != "settings" or count:
        parts.append(plural(count, "mod"))
    size = size_part(item, parts)   # sizeBytes: on modlists/list, and on get and revision since 2c1e4e9
    if size:
        parts.append(size)
    if item.mine and item.followers:
        parts.append(plural(item.followers, "follower"))
    if used_words(used):
        parts.append(used_words(used))
    saved = when(item.updated_at)
    if saved:
        parts.append(f"saved {saved}")
    if item.following and item.changed and item.seen_revision and item.seen_revision < item.revision:
        parts.append("a newer version is available")
    if getattr(item, "gone", False):
        parts.append("it isn’t shared with you any more")
    elif no_longer_shared(item):
        parts.append("the last version you saw stays here")
    return " · ".join(parts)


def shelf_line(item, used=()):
    """A list's one line on My lists, Community and wherever one is chosen: "21 mods and settings · 9.6 GB · used in
    Ragnarok · saved today 00:21". What is in it says what kind of list it is, so the kind isn't named."""
    count = plural(item.mod_count, "mod")
    only = item.kind == "settings" or not item.mod_count and item.kind != "mods"
    parts = ["Settings only" if only else count if item.kind == "mods" else f"{count} and settings"]
    size = "" if only else size_part(item, parts)
    if size:
        parts.append(size)
    if item.owner and not item.mine:
        parts.append(f"by {item.owner}")
    if used_words(used):
        parts.append(used_words(used))
    elif item.mine and item.followers:
        parts.append(plural(item.followers, "follower"))
    if getattr(item, "gone", False):
        parts.append("it isn’t shared with you any more")
    elif no_longer_shared(item):
        parts.append("the last version you saw stays here")
    elif when(item.updated_at):
        parts.append(f"saved {when(item.updated_at)}")
    return " · ".join(parts)


def shelf_badge(item):
    """(words, tone) of the pill beside a list's name, or ("", "neutral"): only what isn't the usual."""
    words, tone = badge(item)
    return ("", "neutral") if words in ("Private", "Up to date") else (words, tone)


def kind_words(kind):
    return KIND_WORDS.get(kind, "List")


# Why a profile can't be shared -------------------------------------------------------------------------------
REFUSALS = {
    "secret": "{key} can’t be shared: passwords and RCON settings stay on the host PC. Take that line out, then "
              "try again.",
    "remote_url": "{key} holds a web address, and shared settings can’t. Take that line out, then try again.",
    "host_owned": "{key} is set by the host PC itself, so a profile can’t carry it. Take that line out, then try "
                  "again.",
    "malformed": "This line isn’t a setting ARK can read: {key}. Fix or take it out, then try again.",
    "repeated": "{key} is there more than once. Keep one line, then try again.",
    "engram": ENGRAM_REFUSED,
    "too_big": "{file} is longer than 200 KB. Shorten it, then try again.",
    "map": "That map name can’t be shared. Use letters, digits and _ only.",
    "missing": "A profile needs its settings.",
    "empty": "A mod list needs at least one mod.",
    "too_many": "A list holds 200 mods at most.",
    "not_allowed": "A mod list holds mods only, no settings.",
}
SETTINGS_REFUSED = ("Sharever refused these settings. Passwords, RCON settings and web addresses can’t be "
                    "shared, and each file holds 200 KB at most.")
TOO_BIG_TO_SHARE = "This profile is too big to share. Shorten its settings, then try again."


# Why a profile can't go into a world (0.5.0: the host's own INI check, ini_safety.profile_problem) ----------------
INTO_WORLD = {
    "secret": "{what} is a password, key or RCON line. Those never go into a world’s settings.",
    "remote_url": "{what} holds a web address. A world’s settings can’t.",
    "host_owned": "{what} is set by the host PC itself.",
    "malformed": "This line isn’t a setting ARK can read: {what}",
    "repeated": "{what} is there more than once.",
    "engram": ENGRAM_REFUSED,
}


PREVIEW_FIX = "Remove that line from the profile to use it."


def world_refusal(problem, preview=False):
    """The line for ``problem`` (file, reason, what). After a press: nothing was written to the world. In a
    preview (``preview``, before anything was pressed) it says what to do instead (22 Dec, shot 21: "Nothing was
    changed in the world" before any button was pressed)."""
    file, reason, what = problem
    words = INTO_WORLD.get(reason, "").format(what=what) if what else ""
    tail = PREVIEW_FIX if preview else "Nothing was changed in the world."
    return f"{file}: {words or 'a line the host can’t apply.'} {tail}"


def refusal_words(error):
    """Words for a profile sharever.app (or Connect's own check first) refused, or None for other errors."""
    code, field = getattr(error, "code", ""), getattr(error, "field", None) or ""
    if code == "payload_too_large":
        return TOO_BIG_TO_SHARE
    if code != "invalid_request" or not field:
        return None
    reason, key = getattr(error, "reason", None), getattr(error, "key", None)
    file = "Game.ini" if field.endswith("gameIni") else "GameUserSettings.ini"
    if reason in REFUSALS and (key or reason not in ("secret", "remote_url", "host_owned", "malformed", "repeated")):
        return REFUSALS[reason].format(key=key, file=file)
    # sharever.app's answer may name what it refused (23 Dec: field, reason and the settings' names): then the
    # same words as for a world say which setting or which mod.
    keys = getattr(error, "keys", ())
    if keys or reason in ("forbidden_key", "remote_url") or re.fullmatch(r"mods\.\d{1,3}\.[a-z]+", field):
        from types import SimpleNamespace
        from ..social import refusal_words as named
        words = named(SimpleNamespace(code=code, field=field, why=reason, keys=keys, local=False))
        if words:
            return words
    if field.startswith("settings"):
        return SETTINGS_REFUSED
    if field == "mods":
        return REFUSALS["empty"]
    return None


class Lines(str):
    """Several lines of one key in a change ("186 lines"); ``lines`` says how many."""

    def __new__(cls, count):
        self = super().__new__(cls, plural(count, "line"))
        self.lines = count
        return self


def ini_changes(old_text, new_text):
    """[(key, old value or None, new value or None)] between two INI texts, key by key, in the new text's order
    then the removed keys. Where several lines of one key change (NPCReplacements, a mod's lists), the values are
    ``Lines``: how many go and come, never only the last one."""
    from collections import Counter
    from ..mods_api import ini_pairs

    def by_key(text):
        found = {}
        for key, value in ini_pairs(text):
            found.setdefault(key, []).append(value)
        return found

    def rest(values, others):
        """``values`` without the ones ``others`` has too, each as often as it is there."""
        there, left = Counter(others), []
        for value in values:
            if there[value]:
                there[value] -= 1
            else:
                left.append(value)
        return left

    old, new = by_key(old_text), by_key(new_text)
    found = []
    for key in [*new, *(key for key in old if key not in new)]:
        before, after = old.get(key, []), new.get(key, [])
        gone, fresh = rest(before, after), rest(after, before)
        if len(gone) > 1 or len(fresh) > 1:
            found.append((key, Lines(len(gone)) if gone else None, Lines(len(fresh)) if fresh else None))
        elif gone or fresh:
            found.append((key, gone[0] if gone else None, fresh[0] if fresh else None))
        elif before and before[-1] != after[-1]:   # the same lines in another order: the last one counts in the game
            found.append((key, before[-1], after[-1]))
    return found


def change_count(changes):
    """How many lines ``ini_changes`` found: each line of a repeated key counts."""
    return sum(max(getattr(old, "lines", 1), getattr(new, "lines", 1)) for _key, old, new in changes)


def change_words(key, old, new):
    if isinstance(old, Lines) or isinstance(new, Lines):
        if old is None or new is None:
            return f"{key}: {old or new}", "Added" if old is None else "Removed"
        return f"{key}: {old if isinstance(old, Lines) else Lines(1)} out, " \
               f"{new if isinstance(new, Lines) else Lines(1)} in", "Changed"
    if old is None:
        return f"{key} = {new}", "Added"
    if new is None:
        return f"{key} = {old}", "Removed"
    return f"{key}: {old} → {new}", "Changed"


def badge(item):
    """(words, tone) for a list's pill: what matters most about it right now."""
    if item.hidden is not None:
        return "Hidden", "error"
    if no_longer_shared(item):
        return "No longer shared", "neutral"
    if item.following and item.changed:
        return "New version", "accent"
    if item.following:
        return "Up to date", "neutral"
    if item.mine:
        words, _icon, tone = VISIBILITY.get(item.visibility, ("", "", "neutral"))
        return words, tone
    return "", "neutral"


# What changed between two versions ---------------------------------------------------------------------------
def _kept_in_order(old_ids, new_ids):
    """The longest run of ids both versions keep in the same order (what didn't move)."""
    rows, cols = len(old_ids), len(new_ids)
    table = [[0] * (cols + 1) for _ in range(rows + 1)]
    for i in range(rows - 1, -1, -1):
        for j in range(cols - 1, -1, -1):
            table[i][j] = table[i + 1][j + 1] + 1 if old_ids[i] == new_ids[j] else max(table[i + 1][j],
                                                                                        table[i][j + 1])
    kept, i, j = set(), 0, 0
    while i < rows and j < cols:
        if old_ids[i] == new_ids[j]:
            kept.add(old_ids[i])
            i, j = i + 1, j + 1
        elif table[i + 1][j] >= table[i][j + 1]:
            i += 1
        else:
            j += 1
    return kept


def changes(old_mods, new_mods):
    """[(kind, entry, words)] from ``old_mods`` to ``new_mods`` (ModEntry tuples), in the new list's order then
    the removed ones: kind is "added", "removed", "moved", "off" or "on"."""
    old = {entry.id: (index, entry) for index, entry in enumerate(old_mods)}
    new_ids = [entry.id for entry in new_mods]
    common_old = [entry.id for entry in old_mods if entry.id in set(new_ids)]
    common_new = [mod_id for mod_id in new_ids if mod_id in old]
    kept = _kept_in_order(common_old, common_new)
    found = []
    for index, entry in enumerate(new_mods):
        if entry.id not in old:
            found.append(("added", entry, "Added" if entry.enabled else "Added, turned off"))
            continue
        before_index, before = old[entry.id]
        if entry.id not in kept:
            found.append(("moved", entry, f"Moved from {ordinal(before_index + 1)} to {ordinal(index + 1)}"))
        if before.enabled != entry.enabled:
            found.append(("on" if entry.enabled else "off", entry, "Turned on" if entry.enabled else "Turned off"))
    present = set(new_ids)
    found.extend(("removed", entry, "Removed") for entry in old_mods if entry.id not in present)
    return found


def change_summary(found, settings_changed=False):
    """One line for a revision's changes (History, board M06): "Dino Storage v2 added" for one change, else
    "+2 mods, −1 mod, 1 moved"; "settings changed" for a profile; "name or text only" when nothing else did."""
    if len(found) == 1 and not settings_changed:
        kind, entry, _words = found[0]
        verb = {"added": "added", "removed": "removed", "moved": "moved", "off": "turned off", "on": "turned on"}
        return f"{mod_name(entry)} {verb.get(kind, 'changed')}"
    counts = {}
    for kind, _entry, _words in found:
        counts[kind] = counts.get(kind, 0) + 1
    parts = []
    if counts.get("added"):
        parts.append(f"+{plural(counts['added'], 'mod')}")
    if counts.get("removed"):
        parts.append(f"−{plural(counts['removed'], 'mod')}")
    if counts.get("moved"):
        parts.append(f"{counts['moved']} moved")
    if counts.get("off"):
        parts.append(f"{counts['off']} turned off")
    if counts.get("on"):
        parts.append(f"{counts['on']} turned on")
    if settings_changed:
        parts.append("settings changed")
    return ", ".join(parts) if parts else "name or text only"


def count_summary(change):
    """The same line from modlists/history's counts (a mods_api.RevisionChange): "+2 mods, 1 moved, settings
    changed"; "name or text only" when nothing else changed."""
    parts = []
    if change.added:
        parts.append(f"+{plural(change.added, 'mod')}")
    if change.removed:
        parts.append(f"−{plural(change.removed, 'mod')}")
    if change.moved:
        parts.append(f"{change.moved} moved")
    if change.toggled:
        parts.append(f"{change.toggled} turned on or off")
    if change.settings_changed:
        parts.append("settings changed")
    return ", ".join(parts) if parts else "name or text only"


CHANGE_LOOK = {"added": ("Plus", "success"), "removed": ("Close", "error"), "moved": ("swap", "secondary"),
               "off": ("Stop", "secondary"), "on": ("Play", "secondary")}


# Widgets ----------------------------------------------------------------------------------------------------
PICTURE_FADE = "fade"   # a picture that arrives fades in over its placeholder (the motion tokens' fade, 180 ms)


class FadePicture(QLabel):
    """A picture's square that fades its picture in when it arrives from the network (22 Dec, faster pictures):
    one from memory shows at once. Only this small square repaints while it fades; reduced motion shows it at
    once."""

    def __init__(self):
        super().__init__()
        self.alpha = 1.0
        self.fade = None

    def set_picture(self, pixmap, fade=False):
        from ..components import motion_ms
        self.setPixmap(pixmap)
        length = motion_ms(PICTURE_FADE) if fade else 0
        if not length:
            self.alpha = 1.0
            return
        from ..frame_clock import ClockAnimation   # the display clock, not Qt's 60 Hz animation timer
        if self.fade is None:
            self.fade = ClockAnimation(self)
            self.fade.valueChanged.connect(self._step)
        self.fade.stop()
        self.fade.setDuration(length)
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.alpha = 0.0
        self.fade.start()

    def _step(self, value):
        self.alpha = float(value)
        self.update()

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        pixmap = self.pixmap()
        if self.alpha >= 1.0 or pixmap is None or pixmap.isNull():
            return super().paintEvent(event)
        painter = QPainter(self)
        painter.setOpacity(self.alpha)
        ratio = pixmap.devicePixelRatio() or 1.0
        width, height = pixmap.width() / ratio, pixmap.height() / ratio
        painter.drawPixmap(QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height), pixmap,
                           QRectF(pixmap.rect()))
        painter.end()
        return None


class ModTile(FadePicture):
    """A mod's square: its Workshop picture once there (mod_pictures, cached on disk), the puzzle icon until then
    and when it has none. The same size either way, so nothing moves when a picture arrives."""

    def __init__(self, mod_id, side=40, icon_name="Puzzle"):
        super().__init__()
        self.mod_id = str(mod_id)
        self.side = side
        self.setObjectName("modPicture")
        self.setFixedSize(side, side)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder = IconTile(icon_name, side)
        holder = QHBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(self.placeholder, 0, Qt.AlignmentFlag.AlignCenter)
        self.has_picture = False

    def show_picture(self, pixmap, fade=False):
        if pixmap is None:
            return
        self.placeholder.hide()
        self.set_picture(pixmap, fade)
        self.has_picture = True


def fill_pictures(owner, pictures, tiles):
    """Give each ModTile in ``tiles`` its picture: at once from memory, the rest off the UI thread (looked up by
    id). A tile gone meanwhile is skipped. Nothing happens without ``pictures``."""
    if pictures is None:
        return False
    ratio = owner.devicePixelRatioF()
    waiting = {}
    for tile in tiles:
        held = pictures.cached(tile.mod_id, tile.side, ratio)
        if held is not None:
            tile.show_picture(held)
        else:
            waiting.setdefault((tile.side, tile.mod_id), []).append(tile)
    if not waiting:
        return False
    import shiboken6

    def arrived(side):
        def done(mod_id, pixmap):
            for tile in waiting.get((side, mod_id), ()):
                if shiboken6.isValid(tile):
                    tile.show_picture(pixmap, fade=True)
                    named = getattr(tile, "on_picture", None)
                    if named is not None:   # the lookup that found the picture read the mod's name too
                        named()
        return done

    asked = False
    for side in sorted({side for side, _ in waiting}):
        ids = [mod_id for size, mod_id in waiting if size == side]
        asked = bool(pictures.want_ids(owner, ids, side, ratio, arrived(side))) or asked
    return asked


def learn_pictures(pictures, client_mods, ids):
    """The picture addresses of ``ids`` that came with Steam's details (ClientModsModel.details, read for the
    sizes and names): those mods need no lookup of their own."""
    details = getattr(client_mods, "details", None)
    if pictures is None or not isinstance(details, dict):
        return
    pictures.learn({mod_id: getattr(details[mod_id], "preview", "") for mod_id in ids if mod_id in details})


class EmptyState(QFrame):
    """A calm card for loading's end: nothing here yet, offline, an error, not on sharever.app yet. An icon
    tile, a short title, a line under it and at most two buttons, all centred."""

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        column = QVBoxLayout(self)
        column.setContentsMargins(28, 26, 28, 26)
        column.setSpacing(8)
        self.tile = IconTile("Puzzle", 44)
        column.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(4)
        self.title = label("", "row-title", wrap=True)
        self.title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.title)
        self.detail = label("", "muted", wrap=True)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.detail)
        self.row = QHBoxLayout()
        self.row.setSpacing(8)
        self.row.addStretch()
        self.row.addStretch()
        column.addSpacing(6)
        column.addLayout(self.row)
        self.buttons = {}
        self.shown = None

    def set(self, glyph, title, detail="", actions=()):
        """``actions``: (words, action, kind, icon name) for each button."""
        shown = (glyph, title, detail, tuple(words for words, *_ in actions))
        if shown == self.shown:
            return
        self.shown = shown
        self.tile.setPixmap(icon(glyph, "accentHighlight", 18).pixmap(18, 18))
        self.title.setText(title)
        self.detail.setText(detail)
        set_shown(self.detail, bool(detail))
        for control in self.buttons.values():
            self.row.removeWidget(control)
            control.hide()
            control.deleteLater()
        self.buttons = {}
        for index, (words, action, kind, glyph_name) in enumerate(actions):
            control = button(words, action, kind, glyph_name)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.row.insertWidget(1 + index, control)
            self.buttons[words] = control
        self.setAccessibleName(f"{title}. {detail}".strip())


def empty_state_card(glyph, title, detail="", actions=()):
    """Board M22's empty and error states as one reusable card: an EmptyState already set. ``actions``:
    (words, action, kind, icon name) for each button, at most two."""
    card = EmptyState()
    card.set(glyph, title, detail, tuple(actions)[:2])
    return card


NO_MATCH_TITLE = "No mods match “{text}”"
NO_MATCH_DETAIL = "Check the spelling, or paste the mod’s ID or its Workshop link."
SEARCH_DOWN_TITLE = "The search isn’t answering"
SEARCH_DOWN_DETAIL = "Steam’s Workshop didn’t reply. Your lists and installed mods still work."


def no_results_card(text, actions=()):
    """Browse found nothing for ``text`` (board M22, "Nothing found")."""
    shown = " ".join(str(text or "").split())
    shown = shown if len(shown) <= 40 else shown[:39] + "…"
    return empty_state_card("Search", NO_MATCH_TITLE.format(text=shown), NO_MATCH_DETAIL, actions)


def search_down_card(retry, code=""):
    """Steam's search can't be reached (board M22): what still works, and Try again (``retry()``)."""
    detail = SEARCH_DOWN_DETAIL + (f" ({code})" if code else "")
    return empty_state_card("Alert", SEARCH_DOWN_TITLE, detail, (("Try again", retry, "primary", "Refresh"),))


class StateCard(QFrame):
    """A one-line state in its own card, its icon beside the words (board M22: AI paused, the day's checks used
    up, a list full)."""

    def __init__(self, glyph="Info", text=""):
        super().__init__()
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 12, 18, 12)
        row.setSpacing(12)
        self.glyph = QLabel()
        self.glyph.setFixedSize(18, 18)
        row.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        self.text = label("", "body", wrap=True)
        row.addWidget(self.text, 1, Qt.AlignmentFlag.AlignVCenter)
        self.set(glyph, text)

    def set(self, glyph, text):
        self.glyph.setPixmap(icon(glyph, "secondary", 16).pixmap(16, 16))
        self.text.setText(text)
        self.setAccessibleName(text)
        set_shown(self, bool(text))


class CodeField(QLineEdit):
    """A share code as ten boxes, five and five (board M05/M07). Typing, pasting, Backspace and Enter work as in
    any field; spaces and dashes are allowed and not shown. Read-only, it shows a list's code."""

    BOX, GAP, SPLIT, HIGH = 36, 5, 14, 46

    def __init__(self, code="", read_only=False):
        super().__init__(code)
        self.tone = None     # "error" or "warning" colours the boxes' borders
        self.setMaxLength(16)
        self.setReadOnly(read_only)
        self.setFixedHeight(self.HIGH)
        self.setFixedWidth(10 * self.BOX + 9 * self.GAP + self.SPLIT)
        self.setAccessibleName("The list’s code")
        self.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.setStyleSheet("QLineEdit { background: transparent; border: none; color: transparent; }")
        if read_only:
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.textChanged.connect(self.update)

    def chars(self):
        return re.sub(r"[\s-]", "", self.text()).upper()[:10]

    def set_tone(self, tone):
        if tone != self.tone:
            self.tone = tone
            self.update()

    def sizeHint(self):   # noqa: N802
        return QSize(self.width(), self.HIGH)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        face = QFont(MONO_FAMILY)
        face.setPixelSize(20)
        face.setWeight(QFont.Weight.Bold)
        painter.setFont(face)
        chars = self.chars()
        caret = len(chars) if self.hasFocus() and not self.isReadOnly() and len(chars) < 10 else -1
        for index in range(10):
            x = index * (self.BOX + self.GAP) + (self.SPLIT if index >= 5 else 0)
            box = QRectF(x + 0.5, 0.5, self.BOX - 1, self.HIGH - 1)
            edge = (tint(self.tone) if self.tone else tint("accent") if index == caret
                    else QColor(255, 255, 255, 40))
            painter.setPen(QPen(edge, 1.5 if self.tone or index == caret else 1))
            painter.setBrush(tint("elevated"))
            painter.drawRoundedRect(box, 9, 9)
            if index < len(chars):
                painter.setPen(tint("text"))
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, chars[index])
        painter.end()


class ChoiceRow(QAbstractButton):
    """One choice of several (who sees a list, which world): a title, a painted round check and a border that turns
    crimson when chosen. A press anywhere on it picks it. ``detail`` only explains, so it waits behind a "?" at the
    row's end (25 Dec); ``fact``: what it says has to be seen before the choice (what would be lost), so it stays a
    line under the title."""

    picked = Signal()

    def __init__(self, title, detail="", fact=False):
        super().__init__()
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(f"{title}. {detail}".strip())
        # Its height follows its width (heightForWidth); its least height is minimumSizeHint, not its hint
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        box = QVBoxLayout(self)
        box.setContentsMargins(46, 11, 16, 11)
        box.setSpacing(1)
        self.title = label(title, "row-title", wrap=True)   # a world's name can be 60 letters long
        self.detail = label(detail, "small", wrap=True)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.title, 1)
        self.why = None
        if detail and not fact:
            self.why = hint(detail)
            top.addWidget(self.why, 0, Qt.AlignmentFlag.AlignVCenter)
        box.addLayout(top)
        box.addWidget(self.detail)
        set_shown(self.detail, bool(detail) and fact)
        self.box = box
        self.toggled.connect(lambda _on: self.update())
        self.clicked.connect(self.picked)

    def sizeHint(self):   # noqa: N802
        return self.box.sizeHint()

    def minimumSizeHint(self):   # noqa: N802
        """Its height at the least: the title and one line of the words under it; a narrower row is as tall as
        its wrapped words (heightForWidth). The box's own minimum is the words wrapped at 1 px, a letter a line:
        it made the Share dialog ~200 px taller than its rows, with empty bands above and below its title
        (22 Dec)."""
        margins = self.box.contentsMargins()
        height = margins.top() + self.title.fontMetrics().lineSpacing() + margins.bottom()
        if not self.detail.isHidden():
            height += self.box.spacing() + self.detail.fontMetrics().lineSpacing()
        return QSize(self.box.minimumSize().width(), height)

    def hasHeightForWidth(self):   # noqa: N802
        return self.box.hasHeightForWidth()

    def heightForWidth(self, width):   # noqa: N802
        height = self.box.totalHeightForWidth(width)
        return height if height > 0 else self.box.totalSizeHint().height()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        chosen = self.isChecked()
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        edge = tint("accent") if chosen else QColor(255, 255, 255, 60 if self.underMouse() else 32)
        painter.setPen(QPen(edge, 1.5 if chosen else 1))
        fill = QColor(tint("accent"))
        fill.setAlpha(26)
        painter.setBrush(fill if chosen else tint("elevated"))
        painter.drawRoundedRect(rect, 12, 12)
        middle = rect.center().y()
        painter.setPen(QPen(tint("accent") if chosen else QColor(255, 255, 255, 90), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(16, middle - 9, 18, 18))
        if chosen:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tint("accent"))
            painter.drawEllipse(QRectF(20.5, middle - 4.5, 9, 9))
        painter.end()

    def enterEvent(self, event):   # noqa: N802
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):   # noqa: N802
        super().leaveEvent(event)
        self.update()


class NoteLine(QWidget):
    """A small icon beside one calm line (an inline answer in a dialog): its tone colours both."""

    def __init__(self, glyph="Info", text="", tone="secondary"):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.glyph = label("", "small")
        self.glyph.setFixedSize(16, 18)
        row.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignTop)
        self.text = label("", "small", wrap=True)
        row.addWidget(self.text, 1)
        self.set(glyph, text, tone)

    def set(self, glyph, text, tone="secondary"):
        self.glyph.setPixmap(icon(glyph, tone, 15).pixmap(15, 15))
        self.text.setText(text)
        self.text.setStyleSheet("" if tone == "secondary" else f"color: {_tone_colour(tone)};")
        set_shown(self, bool(text))


def tint(name):
    """A theme colour by name as a QColor: the season's where it has one, else the design tokens'."""
    from ..components import COLORS
    from ..theme import SEASON, color
    return color(name) if name in SEASON else QColor(COLORS.get(name, name))


def _tone_colour(tone):
    from ..components import COLORS
    return COLORS.get(tone, COLORS["secondary"])
