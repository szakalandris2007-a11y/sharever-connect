"""New world's Mods step (build13, the owner: "adding mods wasn't in the flow"): Steam Workshop mods in the order
ARK loads them.

Search the Workshop by name (workshop_results, 20 Dec) and Add, or paste one or more Workshop IDs or links
(separated by spaces, commas or new lines) and press Add. Each mod shows its Workshop name once Steam answers
(client_mods.fetch_details, the public endpoint that needs no key, asked off the UI thread), can be moved up or
down, turned off or removed. Up to 200, as sharever.app takes. Mods can be changed any time after the world is
made.
"""

import re
import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ..components import Pill, Toggle, button, label, set_shown

MOD_LIMIT = 200
LINK = re.compile(r"(?:[?&]id=)(\d{5,12})")
NUMBER = re.compile(r"(?<![\d])(\d{5,12})(?![\d])")
ADD_HINT = "Workshop IDs or links, one or several"
INTRO = "Search the Workshop, or paste Workshop IDs or links. Mods load top to bottom."
PASTE = "Or paste Workshop IDs or links"
NOTHING_FOUND = "That doesn’t look like a Workshop ID or link."
FULL = f"A world takes up to {MOD_LIMIT} mods."
LIST_FULL = f"A world holds {MOD_LIMIT} mods. Take one off to add another."   # board M22, "A list is full"
NEWER = "Newer on Steam"
NO_MODS = "No mods. Plain ARK."
# build26 (the owner couldn't find the row): New world starts from one of my lists, in one click.
USE_LISTS = "Use one of my lists"
NO_LISTS = "Lists you make under Mods show up here."
SHOW_ALL = "Show all"   # then how many there are
LOADING_LISTS = "Loading your lists…"
USE_LIST = "Use"
LIST_USED = "Mods from {name}"
SETTINGS_USED = "Settings from {name}"
LIST_CHANGED = "Changed from {name}: this world won’t follow it"
LIST_FAILED = "That list couldn’t be read. Try again in a moment."
FOLLOW_UPDATES = "Follow updates"
FOLLOW_LINE = "On: a new version of the list goes into this world at its next start. Off: it keeps this version."
# A list someone else owns: the world gets a copy of what the list holds now, and stays that way unless he
# turns this on himself (worlds/modlist "follow" puts the owner's next version into the world at its next start).
FOLLOW_LINE_THEIRS = ("Off: this world keeps the mods it has now, whatever the owner changes later. On: each new "
                      "version the owner saves goes into this world at its next start.")
MINE_GROUP, FOLLOWING_GROUP = "Mine", "Following"
MOD_SETTINGS = "Mod settings"
SHOWN_LISTS = 4          # lists shown before "Show all"
IN_ACCOUNT, ON_PC, FOLLOWED = "In your account", "On this PC", "Following"
KIND_NAMES = {"mods": "Mod list", "world": "World profile", "settings": "Settings profile"}
KIND_GLYPHS = {"mods": "Puzzle", "world": "Worlds", "settings": "Settings"}


@dataclass(frozen=True)
class ListChoice:
    """One thing New world can start from: a list or profile in the account, or a profile saved on this PC."""
    key: str                    # the list's id, or "pc:<file name>"
    name: str
    kind: str                   # "mods", "world" or "settings"
    mod_count: int = 0
    size_bytes: int | None = None
    mine: bool = True
    where: str = "account"      # "account" or "pc"
    profile: object = None      # the ark_profiles.Profile of one saved on this PC

    @property
    def tag(self):
        return ON_PC if self.where == "pc" else IN_ACCOUNT if self.mine else FOLLOWED

    def words(self):
        """ "Mod list · 16 mods · 2.9 GB": what it is, how many mods and how big, each only when known."""
        parts = [KIND_NAMES.get(self.kind, "List")]
        if self.kind != "settings":
            parts.append(f"{self.mod_count} mod{'s' if self.mod_count != 1 else ''}")
        size = size_words(self.size_bytes)
        if size:
            parts.append(size)
        return " · ".join(parts)


class ListSource(QObject):
    """What New world can start from: my lists and the ones I follow on sharever.app (mod lists, world profiles
    and settings profiles, private ones too), and the profiles saved on this PC. Everything is read off the UI
    thread, and asked for again each time the step is shown: New world is built when Connect starts, before
    sharever.app has said it has lists, so a single read at build time found nothing and the row never came
    (build25, the owner: "the row isn't there")."""

    changed = Signal()

    def __init__(self, ctx, model=None, library=None):
        super().__init__()
        from .mods_page import ModsModel
        self.model = model or ModsModel(ctx)
        self.model.changed.connect(self.changed)
        self.library = library      # () -> ark_profiles.Library or None
        self.local = ()             # ((path, Profile), ...) as last read
        self.reading_local = False

    @property
    def live(self):
        return self.model.live and self.model.api is not None

    def start(self, fresh=False):
        """Read what isn't read yet (``fresh``: read my lists again, a list may have been made meanwhile)."""
        if self.live:
            for scope in ("mine", "following"):
                if self.model.lists.get(scope) is None or fresh or scope in self.model.errors:
                    self.model.load(scope)
        self.read_local()

    def read_local(self):
        if self.library is None or self.reading_local:
            return
        from ..background import read_later
        library = self.library

        def work():
            try:
                shelf = library()
                return tuple(shelf.entries()) if shelf is not None else ()
            except Exception:   # noqa: BLE001 - no profiles on this PC then
                return ()

        def done(found):
            self.reading_local = False
            if tuple(found or ()) != self.local:
                self.local = tuple(found or ())
                self.changed.emit()

        self.reading_local = True
        read_later(self, "new world profiles", work, done)

    def loading(self):
        """My lists are on their way (asked for and not answered yet)."""
        if not self.live:
            return False
        return any(self.model.lists.get(scope) is None and scope not in self.model.errors
                   for scope in ("mine", "following"))

    def choices(self):
        """[ListChoice]: mine first, then followed, then this PC's; each once. A mod list without mods has
        nothing to give and is left out."""
        seen, found = set(), []
        for scope in ("mine", "following") if self.live else ():
            page = self.model.lists.get(scope)
            for item in page.lists if page is not None else ():
                if item.id in seen or getattr(item, "gone", False) or (item.kind == "mods" and not item.mod_count):
                    continue
                seen.add(item.id)
                found.append(ListChoice(item.id, item.name, item.kind, item.mod_count or 0, item.size_bytes,
                                        bool(item.mine)))
        for path, profile in self.local:
            if profile.kind == "mods" and not profile.mods:
                continue
            found.append(ListChoice(f"pc:{getattr(path, 'name', path)}", profile.name or getattr(path, "stem", ""),
                                    profile.kind, len(profile.mods), None, True, "pc", profile))
        return found

    def fetch(self, list_id, done):
        """``done(ModList or None)`` on the UI thread."""
        from ..background import read_later
        from ..mods_api import ModsError
        api = self.model.api

        def work():
            try:
                return api.get(list_id)
            except (ModsError, OSError, ValueError):
                return None

        read_later(self, f"modlist {list_id}", work, done)


class ListChoiceRow(QWidget):
    """One list New world can start from: its kind's icon, its name, what it holds, where it is kept, and Use."""

    used = Signal(object)

    def __init__(self, choice):
        super().__init__()
        from ..components import IconTile, OneLine
        self.choice = choice
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 4, 0, 4)
        row.setSpacing(10)
        row.addWidget(IconTile(KIND_GLYPHS.get(choice.kind, "Puzzle"), 32), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.name = OneLine(choice.name, "row-title")     # another player's words: plain text (OneLine)
        self.name.setProperty("elides", True)
        self.line = OneLine(choice.words(), "small")
        words.addWidget(self.name)
        words.addWidget(self.line)
        row.addLayout(words, 1)
        self.tag = Pill(choice.tag, "neutral")
        row.addWidget(self.tag, 0, Qt.AlignmentFlag.AlignVCenter)
        self.use = button(USE_LIST, lambda: self.used.emit(self.choice), "secondary", "Plus")
        self.use.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.use.setAccessibleName(f"Use {choice.name}")
        row.addWidget(self.use, 0, Qt.AlignmentFlag.AlignVCenter)


def workshop_ids(text):
    """The Workshop ids in pasted text, in order, without repeats: links (…?id=123) and bare numbers."""
    found, seen = [], set()
    text = str(text or "")
    for number in LINK.findall(text) + NUMBER.findall(LINK.sub(" ", text)):
        if number not in seen:
            seen.add(number)
            found.append(number)
    return found


class _Lookup(QObject):
    done = Signal(dict)   # {id: title}


def title_for(mod_id, title=""):
    """A row's name: its own, else the one Connect read for this run (mods/lookup, a search, Steam's details),
    else which Workshop item it is."""
    from ..workshop_search import known_title
    return title or known_title(mod_id) or f"Workshop item {mod_id}"


def size_words(size):
    """ "2.9 GB", "410 MB"; "" when unknown."""
    if not size or size <= 0:
        return ""
    from ..client_mods_qt import size_text
    text = size_text(size)
    return text[:-5] + " GB" if text.endswith(".0 GB") else text


class ModRow(QWidget):
    """One mod in load order (board M18): its number, its tile, its title with its size (or its Workshop id while
    the size isn't known), "Newer on Steam" where that is known, the switch, and move up, down and Remove."""

    moved = Signal(str, int)     # id, -1 up / +1 down
    removed = Signal(str)
    toggled = Signal(str, bool)

    def __init__(self, mod_id, title, enabled, number, details=None, settings=None, details_under=False):
        super().__init__()
        from .mods_parts import ModTile
        self.mod_id = mod_id
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 6, 0, 6)
        row.setSpacing(10)
        self.number = label(f"{number}.", "muted")
        self.number.setFixedWidth(34)
        row.addWidget(self.number)
        self.tile = ModTile(mod_id, 36)
        row.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title = label(title_for(mod_id, title), "row-title", wrap=True)
        words.addWidget(self.title)
        self.detail = label(mod_id, "small")
        words.addWidget(self.detail)
        self.mod_settings = None
        if callable(settings):   # every mod: its form, or the sheet that asks for one
            self.mod_settings = button(MOD_SETTINGS, lambda: settings(mod_id), "link", "Settings")
            self.mod_settings.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.mod_settings.setAccessibleName(f"{MOD_SETTINGS}: mod {mod_id}")
            words.addWidget(self.mod_settings, 0, Qt.AlignmentFlag.AlignLeft)   # its own line: nothing is cut
        row.addLayout(words, 1)
        self.newer = Pill(NEWER, "warning")
        self.newer.hide()
        row.addWidget(self.newer, 0, Qt.AlignmentFlag.AlignVCenter)
        self.details = None
        if callable(details):   # the mod's details sheet (views/mod_sheet.py)
            # New world's narrow column: a link on its own line under the name, so the name keeps its room
            self.details = button("Details", lambda: details(mod_id), "link" if details_under else "ghost", "Info")
            self.details.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.details.setAccessibleName(f"Details of mod {mod_id}")
            if details_under:
                words.addWidget(self.details, 0, Qt.AlignmentFlag.AlignLeft)
            else:
                row.addWidget(self.details, 0, Qt.AlignmentFlag.AlignVCenter)
            from .mods_parts import RowClick   # a click anywhere on the row: its Details too
            self.row_click = RowClick(self, lambda: details(mod_id))
        self.switch = Toggle(f"Use mod {mod_id}")
        self.switch.setChecked(enabled)
        self.switch.toggled.connect(lambda on: self.toggled.emit(mod_id, bool(on)))
        row.addWidget(self.switch, 0, Qt.AlignmentFlag.AlignVCenter)
        self.up = button("", lambda: self.moved.emit(mod_id, -1), "ghost", "Collapse")
        self.up.setAccessibleName(f"Move mod {mod_id} up")
        self.down = button("", lambda: self.moved.emit(mod_id, 1), "ghost", "Expand")
        self.down.setAccessibleName(f"Move mod {mod_id} down")
        self.remove = button("Remove", lambda: self.removed.emit(mod_id), "ghost")
        self.remove.setAccessibleName(f"Remove mod {mod_id}")
        for control in (self.up, self.down, self.remove):
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)

    def show_facts(self, size=None, newer=False):
        """The mod's size (Steam's download size, or what Connect installed) and whether Steam has a newer one:
        shown only when known."""
        self.detail.setText(size_words(size) or self.mod_id)
        set_shown(self.newer, bool(newer))

    def show_mod(self, title, enabled, number, last):
        self.number.setText(f"{number}.")
        self.title.setText(title_for(self.mod_id, title))
        if self.switch.isChecked() != enabled:
            self.switch.blockSignals(True)
            self.switch.setChecked(enabled)
            self.switch.blockSignals(False)
        self.up.setEnabled(number > 1)
        self.down.setEnabled(number < last)


class ModPicker(QWidget):
    """The list of mods for a new world. ``changed`` carries ((id, title, enabled), ...) in load order."""

    changed = Signal(tuple)
    list_used = Signal(object)      # the ModList a pick read (a profile's settings are the page's to take)
    profile_used = Signal(object)   # a profile saved on this PC was picked
    settings_asked = Signal(str)    # Mod settings on a row: the mod's id

    def __init__(self, lookup=None, workshop=None, search=True, lists=None, details=None, mod_settings=False,
                 details_under=False):
        super().__init__()
        self.details_under = details_under   # Details as a link under the row's name (a narrow column)
        self.details = details   # details(mod id, title): a row's Details opens the mod's details sheet
        self.source = lists     # ListSource: start from a list of mine or one I follow
        self.from_list = None   # (list id, revision, ids in order, name) once a list filled the mods
        self.mods_from = None   # (name, ids in order): a profile on this PC filled the mods (never linked)
        self.settings_from = ""   # the profile the page's settings came from, for the "… from" line
        self.settings_was = ""    # and whose they were before the last pick
        self.with_settings = mod_settings   # rows of mods with a settings form get "Mod settings"
        self.lookup = lookup   # ids -> {id: title}; None: Steam's public endpoint, off the UI thread
        self.mods = []         # [[id, title, enabled]]
        self.row_of = {}       # id -> ModRow, kept across changes (a move only reorders)
        self.sizes, self.newer = {}, frozenset()   # set_facts: what the rows show beside each title
        self.answers = _Lookup(self)
        self.answers.done.connect(self.named)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        self.list_row = None
        if lists is not None:
            self.build_lists(box)   # first in the card, above the search and the ID field
        box.addWidget(label(INTRO, "small", wrap=True))
        self.search = None
        if search:
            from .workshop_results import WorkshopResults
            self.search = WorkshopResults(lambda mod_id: any(mod[0] == mod_id for mod in self.mods), workshop,
                                          paste_below=True)   # its "nothing found" points to the paste field
            self.search.add.connect(self.add_found)
            box.addWidget(self.search)
            box.addWidget(label(PASTE, "small"))
        line = QHBoxLayout()
        line.setSpacing(10)
        self.field = QLineEdit()
        self.field.setPlaceholderText(ADD_HINT)
        self.field.setAccessibleName("Workshop IDs or links")
        self.field.returnPressed.connect(self.add_pasted)
        self.field.textChanged.connect(lambda _text: self.say(""))   # the red line never outlives what it was about
        line.addWidget(self.field, 1)
        self.add_button = button("Add", self.add_pasted, "secondary", "Plus")
        line.addWidget(self.add_button)
        box.addLayout(line)
        self.problem = label("", "field-error", wrap=True)
        self.problem.hide()
        box.addWidget(self.problem)
        self.empty = label(NO_MODS, "muted", wrap=True)
        box.addWidget(self.empty)
        from .mods_parts import NoteLine
        self.full = NoteLine("Info", LIST_FULL)   # board M22's "A list is full", while it is
        self.full.hide()
        box.addWidget(self.full)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        box.addLayout(self.rows)
        if lists is not None:
            lists.changed.connect(self.show_lists)
            lists.start()
            self.show_lists()

    # My lists (build26): the first thing in the card, always there
    def build_lists(self, box):
        self.list_row = QWidget()
        column = QVBoxLayout(self.list_row)
        column.setContentsMargins(0, 0, 0, 6)
        column.setSpacing(4)
        column.addWidget(label(USE_LISTS, "row-title"))
        self.list_line = label(NO_LISTS, "small", wrap=True)   # quiet: nothing yet, or on their way
        column.addWidget(self.list_line)
        self.list_rows = QVBoxLayout()
        self.list_rows.setSpacing(0)
        column.addLayout(self.list_rows)
        self.choice_rows = {}       # key -> ListChoiceRow
        self.group_heads = []       # the "Mine" and "Following" headings over the rows
        self.shown_choices = None
        self.all_lists = False
        # Built with its words: a button made without any is an icon alone, held at a square that cuts them.
        self.more_lists = button(SHOW_ALL, self.show_all_lists, "link", "Expand")
        self.more_lists.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.more_lists.hide()
        column.addWidget(self.more_lists, 0, Qt.AlignmentFlag.AlignLeft)
        from .mods_parts import NoteLine
        self.list_note = NoteLine("Check", "")          # "Mods from <list> · Settings from <profile>"
        self.list_note.text.setTextFormat(Qt.TextFormat.PlainText)   # the names are other players' words
        column.addWidget(self.list_note)
        self.follow_row = QWidget()
        follow = QHBoxLayout(self.follow_row)
        follow.setContentsMargins(0, 0, 0, 0)
        follow.setSpacing(10)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(label(FOLLOW_UPDATES, "row-title"))
        self.follow_line = label(FOLLOW_LINE, "small", wrap=True)
        words.addWidget(self.follow_line)
        follow.addLayout(words, 1)
        self.follow = Toggle(FOLLOW_UPDATES)
        self.follow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.follow.setChecked(True)
        follow.addWidget(self.follow, 0, Qt.AlignmentFlag.AlignVCenter)
        self.follow_row.hide()
        column.addWidget(self.follow_row)
        self.changed_note = NoteLine("Info", "")        # "Changed from <list>: this world won't follow it"
        column.addWidget(self.changed_note)
        box.addWidget(self.list_row)

    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        if self.source is not None:
            self.source.start()   # the lists may have come to sharever.app (or been made) since this was built

    def show_all_lists(self):
        self.all_lists = True
        self.shown_choices = None
        self.show_lists()

    def show_lists(self):
        if self.list_row is None:
            return
        # Two groups, each with all three kinds: Mine (in the account, then on this PC), then Following
        choices = sorted(self.source.choices(), key=lambda choice: not choice.mine)
        loading = self.source.loading()
        shown = choices if self.all_lists else choices[:SHOWN_LISTS]
        self.list_line.setText(LOADING_LISTS if loading and not choices else NO_LISTS)
        set_shown(self.list_line, not choices)
        if shown != self.shown_choices:
            self.shown_choices = shown
            for row in self.choice_rows.values():
                self.list_rows.removeWidget(row)
                row.hide()
                row.deleteLater()
            self.choice_rows = {}
            for heading in self.group_heads:
                self.list_rows.removeWidget(heading)
                heading.hide()
                heading.deleteLater()
            self.group_heads = []
            group = None
            for choice in shown:
                if choice.mine != group:
                    group = choice.mine
                    heading = label(MINE_GROUP if group else FOLLOWING_GROUP, "eyebrow")
                    heading.setContentsMargins(0, 8, 0, 2)
                    self.group_heads.append(heading)
                    self.list_rows.addWidget(heading)
                row = ListChoiceRow(choice)
                row.used.connect(self.use_choice)
                self.choice_rows[choice.key] = row
                self.list_rows.addWidget(row)
        rest = len(choices) - len(shown)
        self.more_lists.setText(f"{SHOW_ALL} {len(choices)}")
        set_shown(self.more_lists, rest > 0)

    def use_choice(self, choice):
        """One click: the list's mods are in, in its order (and a profile's settings with them)."""
        if choice.where == "pc":
            # The link to a list is not dropped here: the page may refuse the profile (a line the host can't
            # take), and then the world still has its list. Taking it is what ends the link (set_mods_source).
            self.profile_used.emit(choice.profile)
            return
        if self.source is None:
            return
        for row in self.choice_rows.values():
            row.use.setEnabled(False)

        def got(found):
            import shiboken6
            if not shiboken6.isValid(self):
                return
            for row in self.choice_rows.values():
                if shiboken6.isValid(row):
                    row.use.setEnabled(True)
            if found is None:
                return self.say(LIST_FAILED)
            self.use_list(found)

        self.source.fetch(choice.key, got)

    def use_list(self, found):
        """The list's mods, in its order, in place of what was here; names come from Steam where missing. A
        settings profile holds no mods: the mods stay, and the page takes its settings (``list_used``)."""
        self.say("")
        self.settings_was = self.settings_from   # for the page's Undo
        if found.kind == "settings":
            self.settings_from = found.name
            self.show_link()
            self.list_used.emit(found)
            return
        entries = list(found.mods)[:MOD_LIMIT]
        self.mods = [[entry.id, entry.label or "", bool(entry.enabled)] for entry in entries]
        self.from_list = (found.id, found.revision, tuple(entry.id for entry in entries), found.name)
        self.mods_from = None
        if found.kind == "world":
            self.settings_from = found.name
        if self.list_row is not None:
            # On for a list of mine. Someone else's is copied in and stays as it is (off): its owner's later
            # changes never reach the world unless the player turns Follow updates on.
            mine = getattr(found, "mine", True) is not False
            self.follow.setChecked(mine)
            self.follow_line.setText(FOLLOW_LINE if mine else FOLLOW_LINE_THEIRS)
        self.refresh()
        self.list_used.emit(found)
        missing = [entry.id for entry in entries if not entry.label]
        if missing:
            self.ask_names(missing)

    def forget_list(self):
        """The mods no longer come from a list (a reset, an import, a profile from this PC)."""
        self.from_list = None
        self.mods_from = None
        self.show_link()

    def set_follow(self, on):
        """Follow updates as chosen elsewhere (the short New world sheet); None leaves the list's own default."""
        if on is not None and self.list_row is not None:
            self.follow.setChecked(bool(on))

    def set_settings_source(self, name):
        """The page says whose settings the world has now ("" once they are nobody's: an import, a reset)."""
        if self.settings_from != (name or ""):
            self.settings_from = name or ""
            self.show_link()

    def set_mods_source(self, name):
        """The mods on show came from a profile on this PC: named, never linked."""
        self.from_list = None
        self.mods_from = (name, tuple(mod[0] for mod in self.mods))
        self.show_link()

    def list_link(self):
        """(list id, revision, sync) while the mods are still exactly the chosen list's, else None. ``sync`` is
        worlds/modlist's: "follow" with Follow updates on, "pinned" with it off."""
        if self.from_list is None:
            return None
        list_id, revision, ids, _name = self.from_list
        if tuple(mod[0] for mod in self.mods) != ids:
            return None
        follows = self.list_row is None or self.follow.isChecked()
        return list_id, revision, "follow" if follows else "pinned"

    def show_link(self):
        """What the world has to do with the list now, in words: never dropped without a line."""
        if self.list_row is None:
            return
        # Both sources on one line: "Mods from X · Settings from Y" (a world profile is both)
        settings = SETTINGS_USED.format(name=self.settings_from) if self.settings_from else ""
        if self.from_list is None:
            same = self.mods_from is not None and self.mods_from[1] == tuple(mod[0] for mod in self.mods)
            mods = LIST_USED.format(name=self.mods_from[0]) if same else ""
            self.list_note.set("Check", " · ".join(part for part in (mods, settings) if part))
            self.changed_note.set("Info", "")
            self.follow_row.hide()
            return
        name = self.from_list[3]
        linked = self.list_link() is not None
        mods = LIST_USED.format(name=name) if linked else ""
        self.list_note.set("Check", " · ".join(part for part in (mods, settings) if part))
        self.changed_note.set("Info", "" if linked else LIST_CHANGED.format(name=name), "warning")
        set_shown(self.follow_row, linked)

    def settings_for(self, mod_id):
        """The Mod settings action of a row. Every mod has it: one Connect has a settings form for opens the
        form, any other the sheet that asks for one (the page decides, on ``settings_asked``)."""
        if not self.with_settings:
            return None
        return self.settings_asked.emit

    # Adding
    def open_details(self, mod_id):
        title = next((mod[1] for mod in self.mods if mod[0] == mod_id), "")
        self.details(mod_id, title or "")

    def add_pasted(self):
        if not self.field.text().strip():
            return self.say("")   # an empty Add says nothing (build26)
        ids = workshop_ids(self.field.text())
        if not ids:
            return self.say(NOTHING_FOUND)
        have = {mod[0] for mod in self.mods}
        fresh = [number for number in ids if number not in have]
        room = MOD_LIMIT - len(self.mods)
        if room <= 0 or len(fresh) > room:
            self.say(FULL)
            fresh = fresh[:max(0, room)]
        else:
            self.say("")
        self.mods.extend([number, "", True] for number in fresh)
        blocked = self.field.blockSignals(True)   # emptying the field isn't typing: "A world takes up to…" stays
        self.field.clear()
        self.field.blockSignals(blocked)
        self.refresh()
        if fresh:
            self.ask_names(fresh)

    def add_found(self, item):
        """A search result's Add: at the end of the list, with its name already known."""
        if any(mod[0] == item.id for mod in self.mods):
            return
        if len(self.mods) >= MOD_LIMIT:
            return self.say(FULL)
        self.say("")
        self.mods.append([item.id, item.title, True])
        self.refresh()

    def ask_names(self, ids):
        if self.lookup is not None:
            self.named(self.lookup(ids))
            return

        answers = self.answers

        def work():
            from ..client_mods import fetch_details
            try:
                titles = {key: info.title for key, info in fetch_details(ids).items()}
            except Exception:   # Steam down or a reply it can't read: the ids stay without names
                return
            import shiboken6
            try:
                if shiboken6.isValid(answers):   # the list may be gone (its page rebuilt) after up to 20 s
                    answers.done.emit(titles)
            except RuntimeError:
                pass
        threading.Thread(target=work, name="mod-names", daemon=True).start()

    def named(self, titles):
        from ..workshop_search import remember_titles
        remember_titles(titles)
        changed = False
        for mod in self.mods:
            title = titles.get(mod[0])
            if title and title != mod[1]:
                mod[1] = title
                changed = True
        if changed:
            self.refresh()

    # Changing
    def move(self, mod_id, step):
        index = next(i for i, mod in enumerate(self.mods) if mod[0] == mod_id)
        other = index + step
        if 0 <= other < len(self.mods):
            self.mods[index], self.mods[other] = self.mods[other], self.mods[index]
            self.refresh()

    def remove(self, mod_id):
        self.mods = [mod for mod in self.mods if mod[0] != mod_id]
        self.refresh()

    def toggle(self, mod_id, on):
        for mod in self.mods:
            if mod[0] == mod_id:
                mod[2] = on
        self.changed.emit(self.value())

    def set_facts(self, sizes=None, newer=()):
        """{id: bytes} and the ids with a newer version on Steam, for the rows (only what is known)."""
        sizes, newer = dict(sizes or {}), frozenset(newer or ())
        if (sizes, newer) == (self.sizes, self.newer):
            return
        self.sizes, self.newer = sizes, newer
        for mod_id, row in self.row_of.items():
            row.show_facts(sizes.get(mod_id), mod_id in newer)

    def set_mods(self, mods):
        self.mods = [[str(m[0]), str(m[1] or ""), bool(m[2])] for m in mods]
        self.say("")
        self.refresh()

    def value(self):
        return tuple((mod[0], mod[1], mod[2]) for mod in self.mods)

    def say(self, text):
        if self.problem.property("role") != "field-error":
            self.problem.setProperty("role", "field-error")
            self.problem.style().unpolish(self.problem)
            self.problem.style().polish(self.problem)
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def refresh(self):
        """Rows follow self.mods: gone ones go at once (a row left to deleteLater painted over the next,
        seen in the first shot), new ones are made, and every row takes its place and number."""
        wanted = {mod[0] for mod in self.mods}
        for mod_id in [key for key in self.row_of if key not in wanted]:
            row = self.row_of.pop(mod_id)
            self.rows.removeWidget(row)
            row.hide()
            row.deleteLater()
        for number, (mod_id, title, enabled) in enumerate(self.mods, 1):
            row = self.row_of.get(mod_id)
            if row is None:
                row = self.row_of[mod_id] = ModRow(mod_id, title, enabled, number,
                                                   self.open_details if callable(self.details) else None,
                                                   self.settings_for(mod_id), self.details_under)
                row.moved.connect(self.move)
                row.removed.connect(self.remove)
                row.toggled.connect(self.toggle)
            if self.rows.indexOf(row) != number - 1:
                self.rows.removeWidget(row)
                self.rows.insertWidget(number - 1, row)
            row.show_mod(title, enabled, number, len(self.mods))
            row.show_facts(self.sizes.get(mod_id), mod_id in self.newer)
        self.empty.setVisible(not self.mods)
        set_shown(self.full, len(self.mods) >= MOD_LIMIT)
        if self.search is not None:
            self.search.refresh_added()
        self.show_link()
        self.changed.emit(self.value())
