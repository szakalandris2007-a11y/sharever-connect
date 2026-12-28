"""New world's Mods step (build13, the owner: "adding mods wasn't in the flow"): Steam Workshop mods in the order
ARK loads them. With ``lists`` it also has the lists and profiles to start from, each kind in a window of its own
(``open_lists``), and a row for each that says which one is in use (``source_rows``): New world puts the world
profile's at the top of the page, the mod list's on Mods and the settings profile's on Settings.

Search the Workshop by name (workshop_results, 20 Dec) and Add, or paste one or more Workshop IDs or links
(separated by spaces, commas or new lines) and press Add. Each mod shows its Workshop name once Steam answers
(client_mods.fetch_details, the public endpoint that needs no key, asked off the UI thread), can be moved up or
down, turned off or removed. Up to 200, as sharever.app takes. Mods can be changed any time after the world is
made.
"""

import re
import threading
from dataclasses import dataclass
from types import SimpleNamespace

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from .. import list_pictures
from ..components import Dialog, SpillRow, Toggle, button, hint, label, set_shown
from .mods_art import Capsule, PressCard, RedTile
from .mods_board import Board, Maker, MemberCard
from .mods_doctor import FlowLayout

MOD_LIMIT = 200
LINK = re.compile(r"(?:[?&]id=)(\d{5,12})")
NUMBER = re.compile(r"(?<![\d])(\d{5,12})(?![\d])")
ADD_HINT = "Name, Steam link or ID, one or several"
IDS_HINT = "Steam links or IDs, one or several"   # a picker without the search
NOTHING_FOUND = "That doesn’t look like a Workshop ID or link."
FULL = f"A world takes up to {MOD_LIMIT} mods."
LIST_FULL = f"A world holds {MOD_LIMIT} mods. Take one off to add another."   # board M22, "A list is full"
NO_MODS = "No mods. Plain ARK."
# New world starts from one of my lists in one click. 0.5.7 (the owner: "it dumps my lists here and they can't be
# closed"): the lists are a window of their own; the page only has one row, and only while a list is in use.
# Each kind has its own place on the page: a whole world profile at the top, mod lists at Mods, settings profiles at
# Settings (the owner, 25 Dec). kind -> (the window's title, its icon, what it says while there are none)
CHOOSERS = {"world": ("Choose a world profile", "Worlds", "No world profiles yet. Save one under Mods."),
            "mods": ("Choose a mod list", "Puzzle", "No mod lists yet. Make one under Mods."),
            "settings": ("Choose a settings profile", "Settings", "No settings profiles yet. Save one under Mods.")}
SIGNED_OUT = "Sign in to your Sharever account to see your lists."
NOT_ANSWERING = "Sharever isn’t answering, so your lists can’t be shown."
SOME_MISSING = "Not all of your lists could be read just now."
SIGN_IN, TRY_AGAIN = "Sign in", "Try again"
CHANGE, REMOVE_PICK = "Change", "Remove"
MANAGE_PC = "Manage profiles on this PC"
IMPORT_FILE = "Import from a file…"
IMPORT_FILES, IMPORT_FOLDER = "A ZIP or INI files…", "A folder…"
READING_IMPORT = "Reading the import…"
SHOW_ALL = "Show all"   # then how many there are
LOADING_LISTS = "Loading your lists…"
USE_LIST = "Use"
LIST_USED = "Mods from {name}"
SETTINGS_USED = "Settings from {name}"
BOTH_USED = "Mods and settings from {name}"
LIST_CHANGED = "Changed from {name}: this world won’t follow it"
PC_CHANGED = "Changed from {name}"      # a profile on this PC is never followed
GETTING_LIST = "Getting {name}…"
LIST_FAILED = "That list couldn’t be read. Try again in a moment."
FOLLOW_UPDATES = "Follow updates"
FOLLOW_LINE = "On: a new version of the list goes into this world at its next start. Off: it keeps this one."
# A list someone else owns: the world gets a copy of what the list holds now, and stays that way unless he
# turns this on himself (worlds/modlist "follow" puts the owner's next version into the world at its next start).
FOLLOW_LINE_THEIRS = ("Off: this world keeps the mods it has now. On: each new version the list’s owner saves goes into "
                      "this world at its next start.")
MINE_GROUP, FOLLOWING_GROUP = "Mine", "Following"
SHOWN_LISTS = 12         # lists shown before "Show all"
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
    picture: str | None = None  # the list's own picture (list_pictures.py)

    @property
    def id(self):
        return self.key

    def words(self):
        """ "16 mods · 2.9 GB · on this PC": each only when known."""
        parts = []
        if self.kind != "settings":
            parts.append(f"{self.mod_count} mod{'s' if self.mod_count != 1 else ''}")
        size = size_words(self.size_bytes)
        if size and self.kind != "settings":
            parts.append(size)
        if self.where == "pc":
            parts.append("on this PC")
        return " · ".join(parts) or "Settings only"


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
        self.last_status = ""
        self.model.changed.connect(self.tell)
        self.library = library      # () -> ark_profiles.Library or None
        self.local = ()             # ((path, Profile), ...) as last read
        self.reading_local = False
        # The card is on screen while sharever.app's first answer, or a sign-in, is still to come
        self.social = getattr(ctx, "social", None)
        for name in ("features_known", "changed"):
            signal = getattr(self.social, name, None)
            if hasattr(signal, "connect"):
                signal.connect(self.look_again)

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
        if self.status() != self.last_status:
            self.tell()

    def tell(self):
        self.last_status = self.status()
        self.changed.emit()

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

    def look_again(self, *_args):
        """The link to sharever.app may have changed: the lists are asked for once that makes a difference."""
        if self.status() != self.last_status:
            self.start()
            self.tell()

    def retry(self):
        """Try again: the lists, and first whether sharever.app has them when that is what it didn't answer."""
        if self.live:
            return self.start(fresh=True)
        ask = getattr(self.social, "check_features", None)
        forget = getattr(getattr(self.social, "features", None), "ask_again", None)
        if callable(ask) and callable(forget):
            forget()
            self.tell()
            ask(lambda *_answer: (self.start(fresh=True), self.tell()))

    def status(self):
        """Why there may be no lists to show: "loading", "signed out", "no answer", or "" (they were read, or this
        sharever.app has none)."""
        scopes = ("mine", "following")
        if not self.live:
            if getattr(self.social, "linked", None) is False:
                from ..device_session import ConnectionState
                link = getattr(getattr(self.social, "session", None), "connection", None)
                return "no answer" if getattr(link, "state", None) is ConnectionState.LOST else "signed out"
            routes = getattr(getattr(self.social, "features", None), "routes", None) or {}
            route = routes.get("modlists")
            if route is None:
                return ""
            return {None: "loading", "unknown": "no answer"}.get(route.state, "")
        if self.loading():
            return "loading"
        codes = [self.model.error_codes.get(scope) for scope in scopes]
        if "unauthorized" in codes:
            return "signed out"
        return "no answer" if any(codes) else ""

    def loading(self):
        """My lists are on their way (asked for and not answered yet, or asked again after no answer)."""
        if not self.live:
            return False
        model = self.model
        return any(scope in model.loading if scope in model.errors else model.lists.get(scope) is None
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
                                        bool(item.mine), picture=item.picture))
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


class ListChoiceRow(PressCard):
    """One list to start from: the lists' red picture, its name, what it holds, and Use. A press anywhere uses it."""

    used = Signal(object)

    def __init__(self, choice, api=None):
        super().__init__()
        self.choice = choice
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 10, 12, 10)
        row.setSpacing(12)
        self.picture = RedTile(KIND_GLYPHS.get(choice.kind, "Puzzle"), 44)
        list_pictures.shared().want(self.picture, api, choice)
        row.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.name = label(choice.name, "row-title", wrap=True)     # whole, on a second line when it is long
        self.name.setTextFormat(Qt.TextFormat.PlainText)           # another player's words
        self.line = label(choice.words(), "small", wrap=True)
        words.addWidget(self.name)
        words.addWidget(self.line)
        row.addLayout(words, 1)
        self.use = Capsule(USE_LIST, lambda: self.used.emit(self.choice))
        self.use.setAccessibleName(f"Use {choice.name}")
        row.addWidget(self.use, 0, Qt.AlignmentFlag.AlignVCenter)

    def mousePressEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.use.click()
            return
        super().mousePressEvent(event)


class SourceRow(QFrame):
    """What this world took from one list or profile: its name, Change and Remove. A whole world profile's is a card of
    its own; a mod list's and a settings profile's stand in the header of the card they filled."""

    def __init__(self, kind, change, remove):
        super().__init__()
        from .mods_parts import NoteLine
        self.kind = kind
        framed = kind == "world"
        self.setObjectName("card" if framed else "sourceRow")
        top = QHBoxLayout(self)
        top.setContentsMargins(*((14, 12, 14, 12) if framed else (0, 8, 0, 2)))
        top.setSpacing(14)
        if framed:
            top.addWidget(RedTile(KIND_GLYPHS[kind], 44), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.note = NoteLine("Check", "")          # "Mods from <list>"
        self.changed = NoteLine("Info", "")        # "Changed from <list>: this world won't follow it"
        for line in (self.note, self.changed):
            line.text.setTextFormat(Qt.TextFormat.PlainText)   # the names are other players' words
            words.addWidget(line)
        head = SpillRow(spacing=8, room=240)   # the buttons go under the words in a narrow window
        head.set_words(words)
        self.slot = QWidget()   # Follow updates, in the row that names the list
        slot = QHBoxLayout(self.slot)
        slot.setContentsMargins(0, 0, 8, 0)
        self.slot.hide()
        self.change_button = button(CHANGE, lambda _checked=False: change(kind), "secondary", "swap")
        self.remove_button = button(REMOVE_PICK, lambda _checked=False: remove(kind), "secondary", "trash")
        self.remove_button.setAccessibleName("Remove what this list or profile brought")
        for control in (self.change_button, self.remove_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for control in (self.slot, self.change_button, self.remove_button):
            head.addWidget(control)
        top.addLayout(head, 1)
        self.hide()

    def say(self, words, changed=""):
        self.note.set("Check", words, "text")
        self.changed.set("Info", changed, "warning")
        set_shown(self, bool(words or changed))


def workshop_ids(text):
    """The Workshop ids in pasted text, in order, without repeats: links (…?id=123) and bare numbers."""
    found, seen = [], set()
    text = str(text or "")
    for number in LINK.findall(text) + NUMBER.findall(LINK.sub(" ", text)):
        if number not in seen:
            seen.add(number)
            found.append(number)
    return found


def only_ids(text):
    """The Workshop ids when ``text`` is links and numbers and nothing else, else []: "Ark 20231105" is a name."""
    rest = re.sub(r"https?://\S+|\S*steamcommunity\.com\S*|\bactivemods\b", " ", str(text or ""), flags=re.IGNORECASE)
    return [] if re.search(r"[^\W\d_]", rest) else workshop_ids(text)


class _Lookup(QObject):
    done = Signal(dict)   # {id: title}


def title_for(mod_id, title=""):
    """A row's name: its own, else the one Connect read for this run (mods/lookup, a search, Steam's details),
    else which Workshop item it is."""
    from ..workshop_search import known_title
    return title or known_title(mod_id) or f"Mod {mod_id}"


def size_words(size):
    """ "2.9 GB", "410 MB"; "" when unknown."""
    if not size or size <= 0:
        return ""
    from ..client_mods_qt import size_text
    text = size_text(size)
    return text[:-5] + " GB" if text.endswith(".0 GB") else text


class ModPicker(QWidget):
    """The list of mods for a new world. ``changed`` carries ((id, title, enabled), ...) in load order."""

    changed = Signal(tuple)
    list_used = Signal(object)      # the ModList a pick read (a profile's settings are the page's to take)
    profile_used = Signal(object)   # a profile saved on this PC was picked
    settings_asked = Signal(str)    # Mod settings on a row: the mod's id
    picking = Signal()              # a list is about to go in: everything is still as it was (the page's Undo)
    remove_asked = Signal(str)      # Remove on a source's row: "world", "mods" or "settings"
    manage_asked = Signal()         # Manage profiles on this PC
    import_asked = Signal(str)     # "files" or "folder": Import from a file
    signin_asked = Signal()
    linked = Signal()               # what the world's mods and settings came from is shown anew

    def __init__(self, lookup=None, workshop=None, search=True, lists=None, details=None, mod_settings=False,
                 headed=False):
        """``headed``: the page over it says how many mods there are and how they load, so this doesn't too."""
        super().__init__()
        self.headed = headed
        self.details = details   # details(mod id, title): a row's Details opens the mod's details sheet
        self.source = lists     # ListSource: start from a list of mine or one I follow
        self.from_list = None   # (list id, revision, ids in order, name) once a list filled the mods
        self.mods_from = None   # (name, ids in order): a profile on this PC filled the mods (never linked)
        self.settings_from = ""   # the profile the page's settings came from, for the "… from" line
        self.brought = frozenset()   # the ids the pick put in; one the player adds himself is never among them
        self.chooser = None       # the window with the lists, while it is open
        self.with_settings = mod_settings   # rows of mods with a settings form get "Mod settings"
        self.lookup = lookup   # ids -> {id: title}; None: Steam's public endpoint, off the UI thread
        self.mods = []         # [[id, title, enabled]]
        self.row_of = {}       # id -> MemberCard, kept across changes (a move only reorders)
        self.sizes, self.newer = {}, frozenset()   # set_facts: what the rows show beside each title
        self.answers = _Lookup(self)
        self.answers.done.connect(self.named)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        self.source_rows = {}     # kind -> SourceRow; New world puts each where it belongs
        self.choosing = "mods"    # what the window with the lists shows
        if lists is not None:
            self.build_lists()
        self.search = None
        if search:
            from .workshop_results import WorkshopResults
            self.search = WorkshopResults(lambda mod_id: any(mod[0] == mod_id for mod in self.mods), workshop,
                                          pasted=only_ids)
            self.search.add.connect(self.add_found)
            box.addWidget(self.search)
        self.add_button = button("Add", self.add_pasted, "secondary" if self.search is None else "primary", "Plus")
        self.add_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if self.search is not None:   # 0.5.6: one field for a name, a link or many; Add comes when there are links
            self.field = self.search.field
            self.field.setMaxLength(6000)   # a whole server's list of links; words are cut when sent
            self.search.add_beside(self.add_button)
            self.add_button.hide()
        else:
            line = QHBoxLayout()
            line.setSpacing(10)
            self.field = QLineEdit()
            line.addWidget(self.field, 1)
            line.addWidget(self.add_button)
            box.addLayout(line)
        self.field.setPlaceholderText(IDS_HINT if self.search is None else ADD_HINT)
        self.field.setAccessibleName(self.field.placeholderText())
        self.field.returnPressed.connect(self.entered)
        self.field.textChanged.connect(self.typed)
        self.problem = label("", "field-error", wrap=True)
        self.problem.hide()
        box.addWidget(self.problem)
        self.empty = label(NO_MODS, "muted", wrap=True)
        box.addWidget(self.empty)
        if headed:
            self.empty.hide()
        from .mods_parts import NoteLine
        self.full = NoteLine("Info", LIST_FULL)   # board M22's "A list is full", while it is
        self.full.hide()
        box.addWidget(self.full)
        self.rows = Board(self.move_to)
        self.maker = Maker(self, self.show_rows)
        box.addWidget(self.rows)
        if lists is not None:
            lists.changed.connect(self.show_lists)
            lists.start()
            self.show_link()

    # My lists: what is in use, one row for each kind, and the window they are picked in
    def build_lists(self):
        from .mods_parts import NoteLine
        self.source_rows = {kind: SourceRow(kind, self.open_lists, self.remove_asked.emit) for kind in CHOOSERS}
        self.follow_row = QWidget()
        follow = QHBoxLayout(self.follow_row)
        follow.setContentsMargins(0, 0, 0, 0)
        follow.setSpacing(8)
        follow.addWidget(label(FOLLOW_UPDATES, "small"))
        self.follow_hint = hint(FOLLOW_LINE)
        follow.addWidget(self.follow_hint)
        self.follow = Toggle(FOLLOW_UPDATES)
        self.follow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.follow.setChecked(True)
        follow.addWidget(self.follow, 0, Qt.AlignmentFlag.AlignVCenter)
        self.source_rows["mods"].slot.layout().addWidget(self.follow_row)
        # The lists themselves: only in the chooser's window
        self.lists_box = QWidget(self)
        self.lists_box.hide()
        column = QVBoxLayout(self.lists_box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        self.list_line = label("", "muted", wrap=True)   # why there are none, or not all of them
        column.addWidget(self.list_line)
        self.list_action = button(TRY_AGAIN, self.try_again, "secondary", "Refresh")
        self.signin_button = button(SIGN_IN, self.sign_in, "secondary", "Users")
        for control in (self.list_action, self.signin_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.hide()
            column.addWidget(control, 0, Qt.AlignmentFlag.AlignLeft)
        self.list_problem = NoteLine("Alert", "")       # "Getting <list>…", or that it couldn't be read
        self.list_problem.text.setTextFormat(Qt.TextFormat.PlainText)
        column.addWidget(self.list_problem)
        self.list_grid = QWidget()
        self.list_rows = QVBoxLayout(self.list_grid)
        self.list_rows.setContentsMargins(0, 0, 0, 0)
        self.list_rows.setSpacing(8)
        column.addWidget(self.list_grid)
        self.choice_rows = {}       # key -> ListChoiceRow
        self.group_heads = []       # the headings over the rows
        self.shown_choices = None
        self.all_lists = False
        # Built with its words: a button made without any is an icon alone, held at a square that cuts them.
        self.more_lists = button(SHOW_ALL, self.show_all_lists, "link", "Expand")
        # The files on this PC (export, share, delete): never a second picker, and there only when there are any
        self.manage_button = button(MANAGE_PC, self.manage, "link", "Settings")
        foot = FlowLayout(18)
        for control in (self.more_lists, self.manage_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.hide()
            foot.addWidget(control)
        foot.addWidget(self.build_import())
        column.addLayout(foot)

    def build_import(self):
        """ "Import from a file…": one link, because Windows picks files and folders in two different windows: its
        menu asks which."""
        from ..components import icon
        from ..popover import PopMenu
        self.import_link = button(IMPORT_FILE, None, "link", "Upload")
        self.import_link.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.import_menu = PopMenu(self.import_link, "importMods")
        self.import_actions = {}
        for kind, words, glyph in (("files", IMPORT_FILES, "file"), ("folder", IMPORT_FOLDER, "Folder")):
            action = self.import_menu.addAction(icon(glyph, "secondary", 16), words)
            action.triggered.connect(lambda _checked=False, kind=kind: self.import_from(kind))
            self.import_actions[kind] = action
        self.import_link.clicked.connect(self.import_menu.toggle)
        return self.import_link

    asked = None   # the list that is being read, for the one Use pressed last

    @property
    def in_use(self):
        """The world's mods or settings came from a list or profile picked here."""
        return bool(self.from_list or self.mods_from or self.settings_from)

    def open_lists(self, kind):
        """The lists of one ``kind`` in a window of their own: Esc, × or a press on one closes it. The page under it stays
        as it is."""
        if not self.source_rows:
            return None
        self.close_lists()
        self.choosing, self.all_lists, self.shown_choices = kind, False, None
        title, glyph, _none = CHOOSERS[kind]
        self.list_problem.set("Alert", "")
        self.show_lists()
        dialog = self.chooser = Dialog(self.window(), title, confirm="Close", cancel=None, header_icon=glyph, close_x=True)
        dialog.body.addWidget(self.lists_box)
        self.lists_box.show()
        dialog.finished.connect(self.lists_closed)
        dialog.open()
        return dialog

    def lists_closed(self, _result=None):
        dialog, self.chooser = self.chooser, None
        self.lists_box.hide()
        self.lists_box.setParent(self)
        if dialog is not None:
            dialog.deleteLater()

    def close_lists(self):
        if self.chooser is not None:
            self.chooser.reject()

    def sign_in(self):
        self.close_lists()
        self.signin_asked.emit()

    def manage(self):
        self.close_lists()
        self.manage_asked.emit()

    def import_from(self, kind):
        self.close_lists()
        self.import_asked.emit(kind)

    def try_again(self):
        if self.source is not None:
            self.source.retry()

    # The rows' Workshop pictures, the lists' own way (mods_parts.fill_pictures, mod_pictures' cache)
    client_mods = None    # the app's ClientModsModel: Steam's details it read have the picture addresses
    _pictures = None

    @property
    def pictures(self):
        if self._pictures is None:
            from .. import mod_pictures
            self._pictures = mod_pictures.shared()
        return self._pictures

    def fill_tiles(self):
        """Pictures for the rows that have none yet, asked for together. Nothing is asked while the rows can't
        be seen (another step or tab, a folded card): showEvent does it then."""
        if not self.isVisible() or self.maker.left:   # one lookup for them all, once every card is there
            return
        tiles = [card for card in (self.row_of.get(mod[0]) for mod in self.mods)
                 if card is not None and not card.has_picture]
        if tiles:
            from .mods_parts import fill_pictures, learn_pictures
            learn_pictures(self.pictures, self.client_mods, [tile.mod_id for tile in tiles])
            fill_pictures(self, self.pictures, tiles)

    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        self.fill_tiles()
        if self.source is not None:
            self.source.start()   # the lists may have come to sharever.app (or been made) since this was built

    def show_all_lists(self):
        self.all_lists = True
        self.shown_choices = None
        self.show_lists()

    def show_lists(self):
        if not self.source_rows:
            return
        choices = sorted((choice for choice in self.source.choices() if choice.kind == self.choosing),
                         key=lambda choice: not choice.mine)
        mine = [choice for choice in choices if choice.mine]
        rest = SHOWN_LISTS - (1 if len(mine) < len(choices) else 0)   # room for one he follows, so both groups show
        shown = choices if self.all_lists else (mine[:rest] + choices[len(mine):])[:SHOWN_LISTS]
        status = self.source.status()
        words = {"signed out": SIGNED_OUT, "no answer": SOME_MISSING if choices else NOT_ANSWERING,
                 "loading": "" if choices else LOADING_LISTS}.get(status, "" if choices else CHOOSERS[self.choosing][2])
        if words:
            self.list_line.setText(words)
        set_shown(self.list_line, bool(words))
        set_shown(self.list_action, status == "no answer")
        set_shown(self.signin_button, status == "signed out")
        if shown != self.shown_choices:
            self.shown_choices = shown
            for old in (*self.group_heads, *self.choice_rows.values()):
                self.list_rows.removeWidget(old)
                old.hide()
                old.deleteLater()
            self.choice_rows, self.group_heads, group = {}, [], None
            for choice in shown:
                name = MINE_GROUP if choice.mine else FOLLOWING_GROUP
                if name != group and len(mine) < len(choices):   # one group needs no heading
                    group = name
                    heading = label(name, "row-title")
                    heading.setContentsMargins(0, 8 if self.group_heads else 0, 0, 0)
                    self.group_heads.append(heading)
                    self.list_rows.addWidget(heading)
                row = ListChoiceRow(choice, self.source.model.api if self.source.live else None)
                row.used.connect(self.use_choice)
                self.choice_rows[choice.key] = row
                self.list_rows.addWidget(row)
        rest = len(choices) - len(shown)
        self.more_lists.setText(f"{SHOW_ALL} {len(choices)}")
        set_shown(self.list_grid, bool(shown))
        set_shown(self.more_lists, rest > 0)
        set_shown(self.manage_button, bool(self.source.local))
        set_shown(self.import_link, self.choosing == "world")   # files bring mods and settings together
        if self.chooser is not None:
            self.chooser.fit()

    def use_choice(self, choice):
        """One click: the list's mods are in, in its order (and a profile's settings with them)."""
        self.list_problem.set("Alert", "")
        if choice.where == "pc":
            # The link to a list is not dropped here: the page may refuse the profile (a line the host can't
            # take), and then the world still has its list. Taking it is what ends the link (set_mods_source).
            self.close_lists()
            self.profile_used.emit(choice.profile)
            return
        if self.source is None:
            return
        for row in self.choice_rows.values():
            row.use.setEnabled(False)
        self.list_problem.set("Download", GETTING_LIST.format(name=choice.name))
        asked = self.asked = object()

        def got(found):
            import shiboken6
            if not shiboken6.isValid(self):
                return
            for row in self.choice_rows.values():
                if shiboken6.isValid(row):
                    row.use.setEnabled(True)
            if self.asked is not asked:   # the form was emptied, or the mods came from somewhere else meanwhile
                self.list_problem.set("Alert", "")
                return
            self.asked = None
            if not self.isEnabled():   # the world is being created with the mods it had: this list isn't in it
                found = None
            self.list_problem.set("Alert", LIST_FAILED if found is None else "", "warning")
            if found is not None:
                self.use_list(found)

        self.source.fetch(choice.key, got)

    def use_list(self, found):
        """The list's mods, in its order, in place of what was here; names come from Steam where missing. A
        settings profile holds no mods: the mods stay, and the page takes its settings (``list_used``)."""
        self.say("")
        self.close_lists()
        self.picking.emit()
        if found.kind == "settings" or found.kind == "world" and not found.mods:
            self.settings_from = found.name
            self.show_link()
            self.list_used.emit(found)
            return
        entries = list(found.mods)[:MOD_LIMIT]
        self.mods = [[entry.id, entry.label or "", bool(entry.enabled)] for entry in entries]
        self.from_list = (found.id, found.revision, tuple(entry.id for entry in entries), found.name)
        self.mods_from = None
        self.brought = frozenset(entry.id for entry in entries)
        if found.kind == "world":
            self.settings_from = found.name
        if self.source_rows:
            # On for a list of mine. Someone else's is copied in and stays as it is (off): its owner's later
            # changes never reach the world unless the player turns Follow updates on.
            mine = getattr(found, "mine", True) is not False
            self.follow.setChecked(mine)
            self.explain_follow(FOLLOW_LINE if mine else FOLLOW_LINE_THEIRS)
        self.refresh()
        self.list_used.emit(found)
        missing = [entry.id for entry in entries if not entry.label]
        if missing:
            self.ask_names(missing)

    def explain_follow(self, words):
        self.follow_hint.tip_text = words
        self.follow_hint.setAccessibleDescription(words)

    def forget_list(self):
        """The mods no longer come from a list (a reset, an import, a profile from this PC)."""
        self.asked = None
        self.from_list = None
        self.mods_from = None
        self.brought = frozenset()
        self.show_link()

    def set_follow(self, on):
        """Follow updates as chosen elsewhere (the short New world sheet); None leaves the list's own default."""
        if on is not None and self.source_rows:
            self.follow.setChecked(bool(on))

    def set_settings_source(self, name):
        """The page says whose settings the world has now ("" once they are nobody's: an import, a reset)."""
        if self.settings_from != (name or ""):
            self.settings_from = name or ""
            self.show_link()

    def set_mods_source(self, name):
        """The mods on show came from a profile on this PC: named, never linked."""
        self.asked = None
        self.from_list = None
        self.mods_from = (name, tuple(mod[0] for mod in self.mods))
        self.brought = frozenset(self.mods_from[1])
        self.show_link()

    def own(self, ids):
        """The player put these in himself (search, paste, an import, a Mod Doctor fix): Remove leaves them."""
        self.brought -= frozenset(ids)

    def sources(self):
        """Where the mods and the settings came from, as it stands (``restore_sources`` puts it back)."""
        follow = (self.follow.isChecked(), self.follow_hint.tip_text) if self.source_rows else None
        return SimpleNamespace(from_list=self.from_list, mods_from=self.mods_from, settings_from=self.settings_from,
                               brought=self.brought, follow=follow)

    def restore_sources(self, sources):
        self.from_list, self.mods_from = sources.from_list, sources.mods_from
        self.settings_from, self.brought = sources.settings_from, sources.brought
        if sources.follow is not None and self.source_rows:
            self.follow.setChecked(sources.follow[0])
            self.explain_follow(sources.follow[1])
        self.show_link()

    def list_link(self):
        """(list id, revision, sync) while the mods are still exactly the chosen list's, else None. ``sync`` is
        worlds/modlist's: "follow" with Follow updates on, "pinned" with it off."""
        if self.from_list is None:
            return None
        list_id, revision, ids, _name = self.from_list
        if tuple(mod[0] for mod in self.mods) != ids:
            return None
        follows = not self.source_rows or self.follow.isChecked()
        return list_id, revision, "follow" if follows else "pinned"

    def show_link(self):
        self.say_link()
        self.linked.emit()

    def say_link(self):
        """What the world has to do with the list now, in words: never dropped without a line."""
        if not self.source_rows:
            return
        self.show_lists()
        if self.from_list is None:
            name = self.mods_from[0] if self.mods_from is not None else ""
            still = self.mods_from is not None and self.mods_from[1] == tuple(mod[0] for mod in self.mods)
            changed, linked = PC_CHANGED, False
        else:
            name, still, changed = self.from_list[3], self.list_link() is not None, LIST_CHANGED
            linked = still
        changed = changed.format(name=name) if name and not still else ""
        whole = bool(name) and name == self.settings_from   # one profile gave both: one row says it
        used = {"world": BOTH_USED if still else SETTINGS_USED} if whole else {
            kind: words for kind, words, on in (("mods", LIST_USED, still), ("settings", SETTINGS_USED,
                                                                            self.settings_from)) if on}
        holder = self.source_rows["world" if whole else "mods"].slot
        if self.follow_row.parentWidget() is not holder:
            holder.layout().addWidget(self.follow_row)
        for kind, row in self.source_rows.items():
            set_shown(row.slot, linked and row.slot is holder)
            row.say(used[kind].format(name=self.settings_from if kind == "settings" else name) if kind in used else "",
                    changed if kind == ("world" if whole else "mods") else "")

    # Adding
    def open_details(self, mod_id):
        title = next((mod[1] for mod in self.mods if mod[0] == mod_id), "")
        if callable(self.details):
            self.details(mod_id, title or "")

    def typed(self, text):
        self.say("")   # the red line never outlives what it was about
        if self.search is not None:
            count = len(only_ids(text))
            self.add_button.setText("Add" if count < 2 else f"Add {count} mods")
            set_shown(self.add_button, bool(count))

    def entered(self):
        """Enter: links and IDs go in; a name is searched for (the search's own Enter)."""
        if self.search is None or only_ids(self.field.text()):
            self.add_pasted()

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
        self.own(fresh)
        self.mods.extend([number, "", True] for number in fresh)
        said = self.problem.text()
        self.field.clear()
        self.say(said)   # emptying the field isn't typing: "A world takes up to…" stays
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
        self.own((item.id,))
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
    def shift(self, mod_id, where):
        """More: a step earlier (-1) or later (1), or "first" and "last"."""
        index = self.index_of(mod_id)
        if index is not None:
            self.move_to(mod_id, {"first": 0, "last": len(self.mods)}[where] if isinstance(where, str)
                         else index + (where if where < 0 else where + 1))

    def index_of(self, mod_id):
        return next((index for index, mod in enumerate(self.mods) if mod[0] == mod_id), None)

    def move_to(self, mod_id, place):
        """Put a mod at ``place`` (0 .. count, in the order before the move): where a dragged card was dropped."""
        index = self.index_of(mod_id)
        place = max(0, min(len(self.mods), place))
        if index is None or place in (index, index + 1):
            return
        mod = self.mods.pop(index)
        self.mods.insert(place - 1 if place > index else place, mod)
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
        for card in self.row_of.values():
            self.say_mod(card)

    def set_mods(self, mods):
        self.mods = [[str(m[0]), str(m[1] or ""), bool(m[2])] for m in mods]
        self.say("")
        self.refresh()

    read_only = False

    def set_read_only(self, on):
        """Nothing in the list can be changed here; its Details and Mod settings can be opened."""
        if bool(on) == self.read_only:
            return
        self.read_only = bool(on)
        for control in (self.search, self.field, self.add_button):
            if control is not None:
                control.setEnabled(not on)
        if self.search is not None:
            set_shown(self.search, not on)
        for card in self.row_of.values():
            card.set_editable(not on)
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
        """The cards follow self.mods: gone ones go at once, new ones are made, and every one takes its place."""
        wanted = {mod[0] for mod in self.mods}
        for mod_id in [key for key in self.row_of if key not in wanted]:
            del self.row_of[mod_id]   # the board takes the card away
        self.maker.start([lambda mod_id=mod[0]: self.make_card(mod_id) for mod in self.mods
                          if mod[0] not in self.row_of])
        self.show_rows()
        self.empty.setVisible(not self.mods and not self.headed)
        set_shown(self.full, len(self.mods) >= MOD_LIMIT)
        if self.search is not None:
            self.search.refresh_added()
        self.show_link()
        self.changed.emit(self.value())

    def make_card(self, mod_id):
        """Every mod has settings to open: one Connect has a form for opens the form, any other (under More) the sheet
        that asks for one. The page decides, on ``settings_asked``."""
        from .mods_list_settings import info_for
        act = {"details": self.open_details, "switch": self.toggle, "move": self.shift, "remove": self.remove}
        info = info_for(mod_id) if self.with_settings else None
        if self.with_settings:
            act["settings"] = self.settings_asked.emit
        card = self.row_of[mod_id] = MemberCard(mod_id, title_for(mod_id), act, info is not None and bool(info.fields))
        card.on_picture = lambda: self.say_mod(card)   # the lookup that found its picture read these too
        card.set_editable(not self.read_only)

    def say_mod(self, card):
        from ..workshop_search import known_size
        mod_id = card.mod_id
        card.show_name(title_for(mod_id, next((mod[1] for mod in self.mods if mod[0] == mod_id), "")))
        card.set_facts(size_words(self.sizes.get(mod_id) or known_size(mod_id)), mod_id in self.newer)

    def show_rows(self):
        """Every card there is, as the mods stand now."""
        cards = []
        for index, (mod_id, _title, enabled) in enumerate(self.mods):
            card = self.row_of.get(mod_id)
            if card is None:
                break   # a long list's next cards come between two frames
            card.set_on(enabled)
            card.set_place(index, len(self.mods))
            self.say_mod(card)
            cards.append(card)
        self.rows.show_cards(cards)
        set_shown(self.rows, bool(cards))
        self.fill_tiles()
