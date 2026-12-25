"""One list on the Mods page (Mods 0.5.0, part A, boards M04, M06, M09, M10): its mods in load order, what you
can do with it, and the dialogs about its versions: What changed, History and the save conflict.

Your own list is changed here and saved as a whole at the revision it was read at (modlists/save with
expectedRevision). When the list was saved somewhere else meanwhile, sharever.app answers 409 with the current
revision and the conflict dialog offers the newer one, your edit as a copy, or a look at what changed; nothing is
lost silently. A list you follow is read only: Save a copy makes one you can change."""

from dataclasses import replace

import shiboken6
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainterPath
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from .. import list_pictures
from ..background import read_later
from ..components import (Dialog, IconTile, Pill, Skeleton, SpillRow, button, card, confirm, hint, icon, label, set_shown)
from ..mod_progress import size_words
from ..mod_tags import tag_label
from ..mods_api import MAX_MODS, ModEntry
from ..popover import PopMenu
from ..theme import TabStrip, font
from .docked import DockedStrip
from .mods_art import RedTile
from .mods_board import Board, Maker, MemberCard
from .mods_parts import (CHANGE_LOOK, KIND_ICONS, EmptyState, ModTile, NoteLine, badge, bytes_words, change_summary,
                         change_words, changes, count_summary, fill_pictures, ini_changes, kind_words, mod_name,
                         no_longer_shared, plural, refusal_words, when)

FULL = f"A list holds {MAX_MODS} mods. Take one off to add another."
LOAD_ORDER = "Number 1 loads first. When two mods change the same thing, the earlier one wins."
DRAG_ORDER = "Number 1 loads first. Drag a mod to another place, or use its More."
CHOOSE_PICTURE, CHANGE_PICTURE, REMOVE_PICTURE = "Choose a picture", "Change picture", "Remove picture"
NO_PICTURE = "This list can’t have a picture of its own."
PICTURE = 104           # the list's own picture beside its name
SEE_CHANGES = "See what changed"
PARTS = (("mods", "Mods"), ("settings", "Settings"))
DESCRIPTION_MAX = 600   # modlists/save's description
NO_LINKS = "Links aren’t allowed in the text of a list in Community. Take the link out, then save."
HISTORY_READ = 11       # revisions History reads for its one-line summaries (the 10 shown and the one before)
NOT_KEPT = "That version isn’t kept any more: a list keeps its last 20 versions."
HISTORY_SHOWN = 10
LIST_GONE = "Sharever doesn’t have this list any more, or it isn’t yours."
HIGHLIGHT_MS = 2400     # how long Show in list lights a row
LEAVE_WAIT_MS = 20_000  # Back waits this long for a save on its way (a call gives up after 15 s), then it asks
LEAVING = "Saving your changes first. This list closes when they’re saved."
NEWER_KEPT = ("This list has a newer version now. Your changes here are kept, but not saved yet: press Save changes to "
              "choose which to use.")


class ListStrip(DockedStrip):
    """The docked bar of the Mods page while an open list has changes: Discard and Save changes stay in sight however
    long the list is. The list's own bar, its last row, is there only where there is no window (a test)."""

    def __init__(self, stack, index, page, room=lambda height: None):
        super().__init__(stack, index, page, room)
        self.setObjectName("listStrip")
        self.words = label("", "row-title", wrap=True)
        self.row.addWidget(self.words, 1)
        self.discard = button("Discard", lambda: page.screen and page.screen.discard_changes(), "secondary")
        self.save = button("Save changes", lambda: page.screen and page.screen.save_changes(), "primary", "Save")
        for control in (self.discard, self.save):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.row.addWidget(control)
        page.strip = self

    def follow(self):
        screen = self.page.screen if self.here() else None
        if screen is None or not screen.wants_bar():
            self.fold(False)
            return
        self.words.setText(screen.bar_words.text())
        self.save.setText(screen.save.text())
        self.save.setEnabled(screen.save.isEnabled())
        self.discard.setEnabled(screen.discard.isEnabled())
        set_shown(self.discard, not screen.discard.isHidden())
        self.fold(True)


class ListScreen(QWidget):
    """A list's own screen inside the Mods page. ``view`` is the ModsView (its model, toast and dialogs);
    ``item`` the list's summary, or None with ``name`` for a new list that isn't saved yet."""

    closed = Signal()

    def __init__(self, view, item=None, name="", back_words="My lists", kind="mods"):
        super().__init__()
        self.view, self.model = view, view.model
        self.item = item
        self.full = None
        self.kind = item.kind if item is not None else kind   # mods, settings or world (a new list: as chosen)
        self.name = name or (item.name if item is not None else "")
        self.draft = []               # the mods as shown (ModEntry), your edits included
        self.saving = False
        self.tag_pills = []
        self.leaving = False          # Back was pressed while a save is on its way: it closes after the answer
        self.after_leaving = None     # what the page does once it closed (the tab or list pressed meanwhile)
        self.leave_timer = QTimer(self)
        self.leave_timer.setSingleShot(True)
        self.leave_timer.setInterval(LEAVE_WAIT_MS)
        self.leave_timer.timeout.connect(self.leave)
        self.rows = {}                # mod id -> its MemberCard
        self.on_pc = None             # mod_sync.ListOnPc: the list's mods against this PC, once read
        self.on_pc_ids = None         # the mod ids that answer was read for
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        self.back = button(back_words, self.close_screen, "link", "Back")   # as "Worlds" stands: in line with the title
        self.back.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        column.addWidget(self.back, 0, Qt.AlignmentFlag.AlignLeft)
        from .mods_doctor import FlowLayout
        top = QHBoxLayout()
        top.setSpacing(18)
        self.picture = ListPicture(KIND_ICONS.get(self.kind, "Puzzle"), PICTURE)
        self.picture.pressed.connect(self.choose_picture)
        top.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(6)
        # The whole name, always: on one line with the badge right after it, and one too long for that takes the
        # row's whole width in as many lines as it needs, the badge under it (never a word per line beside it).
        self.title = label(self.name, "title", wrap=True)
        self.pill = Pill("", "neutral")
        named = SpillRow(spacing=12, tight=True, room=lambda: self.title.fontMetrics().horizontalAdvance(
            self.title.text()) + 2)
        named.addWidget(self.title)
        named.addWidget(self.pill)
        words.addLayout(named)
        self.count = label("", "muted", wrap=True)   # one line of facts: how many, how big, who made it, when
        words.addWidget(self.count)
        self.about_text = label("", "body", wrap=True)   # somebody else's words about their list
        self.about_text.setTextFormat(Qt.TextFormat.PlainText)
        words.addWidget(self.about_text)
        self.tag_row = QWidget()
        self.tags = FlowLayout(6)
        self.tag_row.setLayout(self.tags)
        words.addWidget(self.tag_row)
        # The tools wrap onto a second line in a narrow window (23 Dec, 1024x700: "Check list", "Add mods" were cut)
        self.tools = FlowLayout(8)
        self.tool_buttons = {}
        words.addSpacing(8)
        words.addLayout(self.tools)
        words.addStretch(1)
        top.addLayout(words, 1)
        column.addLayout(top)
        self.fact_links = {}          # what a world of yours is behind on, and the way to look at it
        self.behind = QWidget()
        behind = QHBoxLayout(self.behind)
        behind.setContentsMargins(0, 0, 0, 0)
        behind.setSpacing(10)
        self.behind_words = NoteLine("Info", "")
        self.behind_words.text.setTextFormat(Qt.TextFormat.PlainText)
        behind.addWidget(self.behind_words, 1)
        self.behind_link = button(SEE_CHANGES, self.see_behind, "secondary", "swap")
        self.behind_link.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        behind.addWidget(self.behind_link)
        self.behind.hide()
        column.addWidget(self.behind)
        self.about, about = card(spacing=6, margins=(20, 14, 20, 14))
        about_head = QHBoxLayout()
        about_head.addWidget(label("Description", "row-title"))
        about_head.addStretch()
        self.about_count = label("", "small")
        about_head.addWidget(self.about_count)
        about.addLayout(about_head)
        self.description = QPlainTextEdit()
        what = "list" if self.kind == "mods" else "profile"
        self.description.setAccessibleName(f"The {what}’s description")
        self.description.setPlaceholderText(f"What the {what} is for, in a line or two")
        self.description.setFixedHeight(64)
        self.description.setTabChangesFocus(True)
        self.description.setFocusPolicy(Qt.FocusPolicy.ClickFocus)   # no focus ring before a click
        self.description.textChanged.connect(self.description_typed)
        about.addWidget(self.description)
        self.about_note = NoteLine("Alert", "")
        about.addWidget(self.about_note)
        self.about.hide()
        self.settings_card = None     # a settings or world profile's settings (mods_kinds.SettingsCard)
        # A world profile has two sides, each long: its mods and its settings
        self.parts = TabStrip()
        for key, words in PARTS:
            self.parts.add(key, words, lambda k=key: self.show_part(k))
        self.parts.select("mods")
        column.addWidget(self.parts, 0, Qt.AlignmentFlag.AlignLeft)
        self.note = NoteLine("Info", "")
        column.addWidget(self.note)
        self.skeleton = Skeleton(4, "Loading the list")
        column.addWidget(self.skeleton)
        self.state = EmptyState()
        self.state.hide()
        page = column
        self.settings_part, self.mods_part = QWidget(), QWidget()
        for part in (self.settings_part, self.mods_part):
            page.addWidget(part)
        column = QVBoxLayout(self.settings_part)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        self.settings_holder = QVBoxLayout()
        column.addLayout(self.settings_holder)
        from .mods_list_settings import ModSettingsSection
        self.mod_settings_section = ModSettingsSection(self)   # a settings profile's mods with values, each Edit
        column.addWidget(self.mod_settings_section)
        column = QVBoxLayout(self.mods_part)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        head = QHBoxLayout()
        head.setSpacing(12)
        from .mods_get_all import GetAll
        self.get_all = GetAll(self, getattr(view, "ctx", None))   # Download all: the mods this PC still needs
        self.get_all.statuses.connect(self.render_statuses)
        holder = QVBoxLayout()   # "All 21 mods ready", or the download, beside Add mods
        holder.setSpacing(4)
        holder.addWidget(self.get_all)
        self.order = QWidget()   # "Load order" and what that is, behind its "?"
        order = QHBoxLayout(self.order)
        order.setContentsMargins(0, 0, 0, 0)
        order.setSpacing(6)
        order.addWidget(label("Load order", "row-title"))
        order.addWidget(hint(DRAG_ORDER if self.mine else LOAD_ORDER), 0, Qt.AlignmentFlag.AlignVCenter)
        order.addStretch(1)
        holder.addWidget(self.order)
        head.addLayout(holder, 1)
        self.add = button("Add mods", self.toggle_search, "secondary", "Plus")
        self.add.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        head.addWidget(self.add, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(head)
        self.search = None            # the Workshop search, made on first Add mods
        self.search_holder = QVBoxLayout()
        column.addLayout(self.search_holder)
        self.board = Board(self.move_to)
        self.maker = Maker(self, self.show_board)
        column.addWidget(self.board)
        column = page
        column.addWidget(self.state)
        column.addWidget(self.about)   # after the mods: they are what one comes for
        self.bar, bar = card(kind="card", spacing=0, margins=(18, 12, 18, 12))
        line = QHBoxLayout()
        line.setSpacing(10)
        self.bar_words = label("", "small", wrap=True)
        line.addWidget(self.bar_words, 1)
        self.discard = button("Discard", self.discard_changes, "secondary")
        self.save = button("Save changes", self.save_changes, "primary", "Save")
        for control in (self.discard, self.save):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            line.addWidget(control)
        bar.addLayout(line)
        column.addWidget(self.bar)
        column.addStretch()
        if item is None:
            self.loaded_list(None)
        else:
            self.load()

    # Reading ----------------------------------------------------------------------------------------------
    @property
    def mine(self):
        return self.item is None or self.item.mine

    def still(self, act):
        """``act`` for an answer that may come after this screen is gone: then it does nothing."""
        return lambda *answer: act(*answer) if shiboken6.isValid(self) else None

    def load(self, then=None):
        self.skeleton.show()
        self.state.hide()
        self.board.hide()

        def got(full):
            self.loaded_list(full)
            if then is not None:
                then(full)

        def failed(error):
            self.skeleton.hide()
            self.state.set("Alert", "This list couldn’t be read", self.model.words(error),
                           (("Try again", lambda: self.load(then), "primary", "Refresh"),))
            self.state.show()

        self.model.get(self.item.id, self.still(got), self.still(failed))

    def read_again(self):
        """The list as sharever.app has it now (it was published or taken out); what isn't saved here stays."""
        if shiboken6.isValid(self) and self.item is not None:
            self.model.get(self.item.id, self.still(self.take), self.still(
                lambda error: self.note.set("Alert", self.model.words(error), "warning")))

    def content(self):
        """What Save sends of the list as shown: (mods, settings, description)."""
        return tuple(self.draft), self.settings_now(), self.description_now()

    def take(self, full, sent=None):
        """``full`` is the list as sharever.app has it now; what was changed here and isn't saved stays on top of
        it. Never over somebody else's save: when that changed the same part (the mods, the settings or the
        description), the version this screen was read at stays, so the next Save is refused and asks which to
        use. ``sent``: the content this PC itself just saved, which ``full`` is."""
        from .mods_kinds import same_settings
        old = self.full
        if old is not None and full.revision < old.revision:
            return   # an answer from before a newer save: nothing in it is news
        same = (lambda one, two: [(e.id, e.enabled) for e in one] == [(e.id, e.enabled) for e in two],
                same_settings, lambda one, two: (one or "") == (two or ""))
        if sent is not None:   # the answer to a save may not say which mods Steam no longer has: as it was here
            gone = {entry.id for entry in self.draft if entry.unavailable}
            full = replace(full, mods=tuple(replace(entry, unavailable=entry.unavailable or entry.id in gone)
                                            for entry in full.mods))
        mine = self.content()
        base = sent or (tuple(old.mods), old.settings, old.description)
        newest = (tuple(full.mods), full.settings, full.description)
        kept = [not equal(own, was) and not equal(own, now)
                for equal, own, was, now in zip(same, mine, base, newest)] if self.mine else [False] * 3
        if sent is None and any(keep and not equal(was, now)
                                for keep, equal, was, now in zip(kept, same, base, newest)):
            self.full = self.item = replace(old, visibility=full.visibility, share_code=full.share_code,
                                            followers=full.followers, published_at=full.published_at,
                                            hidden=full.hidden, picture=full.picture,
                                            takes_picture=full.takes_picture)
            self.redraw()
            self.note.set("Alert", NEWER_KEPT, "warning")
            return
        self.loaded_list(full)
        if not any(kept):
            return
        if kept[0]:
            self.draft = list(mine[0])
        if kept[1]:
            self.settings_card.set_settings(mine[1], loaded=False)
        if kept[2]:
            self.description.blockSignals(True)
            self.description.setPlainText(mine[2])
            self.description.blockSignals(False)
            self.render_about()
        self.changed()

    def loaded_list(self, full):
        self.full = full
        if full is not None:
            self.item = full
            self.name = full.name
            self.kind = full.kind
        self.draft = list(full.mods) if full is not None else []
        if self.settings_card is not None:
            self.settings_card.set_settings(full.settings if full is not None else None)
        self.description.blockSignals(True)
        self.description.setPlainText(full.description if full is not None else "")
        self.description.blockSignals(False)
        self.about_note.set("Alert", "")
        self.skeleton.hide()
        self.state.hide()
        self.redraw()
        self.read_on_pc()

    def description_now(self):
        return self.description.toPlainText()[:DESCRIPTION_MAX]

    def description_typed(self):
        text = self.description.toPlainText()
        if len(text) > DESCRIPTION_MAX:   # plain text, 600 at most (modlists/save's schema)
            self.description.blockSignals(True)
            self.description.setPlainText(text[:DESCRIPTION_MAX])
            cursor = self.description.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.description.setTextCursor(cursor)
            self.description.blockSignals(False)
            text = text[:DESCRIPTION_MAX]
        self.about_count.setText(f"{len(text)} / {DESCRIPTION_MAX}")
        self.about_note.set("Alert", "")
        self.render_bar()

    def render_about(self):
        mine = self.mine
        text = self.full.description if self.full is not None else ""
        self.description.setReadOnly(not mine)
        set_shown(self.description, mine)
        set_shown(self.about_count, mine)
        self.about_count.setText(f"{len(self.description.toPlainText())} / {DESCRIPTION_MAX}")
        self.about_text.setText(text)
        set_shown(self.about_text, not mine and bool(text))
        set_shown(self.about, mine)
        for old in self.tag_pills:
            self.tags.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.tag_pills = [Pill(tag_label(tag), "neutral") for tag in getattr(self.full, "tags", ()) or ()]
        for pill in self.tag_pills:
            self.tags.addWidget(pill)
        set_shown(self.tag_row, bool(self.tag_pills))

    # This PC and Steam ------------------------------------------------------------------------------------
    def read_on_pc(self, force=False):
        """The list's mods against this PC (ready, sizes, newer on Steam), read off the UI thread. ``force``:
        read again though the mods are the same (a download just ended)."""
        client = getattr(self.view.ctx, "client_mods", None) if hasattr(self.view, "ctx") else None
        ids = tuple(entry.id for entry in self.draft)
        if client is None or not ids or not self.holds_mods() or (frozenset(ids) == self.on_pc_ids and not force):
            return   # a new order alone changes nothing on this PC
        self.on_pc_ids = frozenset(ids)
        from ..mod_sync import list_on_pc
        engine = getattr(client, "engine", None)
        details = dict(getattr(client, "details", None) or {})
        fetch = getattr(client, "fetch", None)

        finder = getattr(client, "_engine", None)   # ARK's folder is looked for once, on a worker thread

        def work():
            found = engine if engine is not None or not callable(finder) else finder()
            return list_on_pc(found, ids, details, fetch)

        def done(found):
            if found is None:
                return
            known = getattr(client, "details", None)
            if isinstance(known, dict):
                for number, info in found.fetched.items():
                    known.setdefault(number, info)   # asked once per mod, as Settings does
            from ..workshop_search import remember_titles   # the answer that gave the sizes names the mods too
            remember_titles({number: getattr(info, "title", "") for number, info in found.fetched.items()})
            sizes = getattr(client, "disk", None)
            if isinstance(sizes, dict):
                sizes.update(found.disk)
            self.on_pc = found
            self.render_facts()
            self.render_count()
            self.render_rows()

        read_later(self, f"list on pc {id(self)}", work, done)

    def size_of(self, mod_id):
        if self.on_pc is not None and mod_id in self.on_pc.sizes:
            return self.on_pc.sizes[mod_id]
        from ..workshop_search import known_size
        return (self.model.mod_size(mod_id) if hasattr(self.model, "mod_size") else None) or known_size(mod_id)

    def disk_of(self, mod_id):
        """Its measured size on disk in Steam's current version (ClientModsModel.disk_size), else None."""
        look = getattr(getattr(getattr(self.view, "ctx", None), "client_mods", None), "disk_size", None)
        return look(mod_id) if callable(look) else None

    def newer_ids(self):
        return {mod_id for mod_id, _title, _when in self.on_pc.newer} if self.on_pc is not None else set()

    def total_size(self):
        """The list's size: sharever.app's when it sent one, else the sum when every mod's size is known."""
        full = self.full
        if full is not None and not self.dirty() and (full.size_bytes or 0) > 0:
            return full.size_bytes
        sizes = [self.size_of(entry.id) for entry in self.draft]
        return sum(sizes) if sizes and all(size for size in sizes) else None

    def render_count(self):
        """"21 mods · 9.6 GB · 3 followers · saved today 00:21", with the maker's name on somebody else's."""
        full, count = self.full, len(self.draft)
        parts = [] if self.kind == "mods" else [kind_words(self.kind)]
        if self.holds_mods():
            enabled = sum(1 for entry in self.draft if entry.enabled)
            parts.append(plural(count, "mod") + (f", {enabled} on" if enabled != count else ""))
            size = self.total_size()
            if size:
                parts.append(size_words(size).removesuffix(" download"))
        if full is not None:
            if not full.mine:
                parts.append(f"by {full.owner or 'a player'}")
            if full.followers:
                parts.append(plural(full.followers, "follower"))
            if when(full.updated_at):
                parts.append(f"saved {when(full.updated_at)}")
        self.count.setText(" · ".join(parts))

    def settings_now(self):
        """The settings as shown (a settings or world profile), else None."""
        return self.settings_card.value() if self.settings_card is not None else None

    def holds_mods(self):
        return self.kind in ("mods", "world")

    # Showing ----------------------------------------------------------------------------------------------
    def redraw(self):
        full = self.full
        self.title.setText(self.name)
        words, tone = badge(full) if full is not None else ("Not saved yet", "accent")
        self.pill.set(words, tone)
        set_shown(self.pill, bool(words))
        self.picture.set_glyph(KIND_ICONS.get(self.kind, "Puzzle"))
        self.render_picture()
        self.render_tools()
        self.render_facts()
        self.render_about()
        self.render_settings()
        self.render_count()
        set_shown(self.add, self.mine and self.holds_mods())
        set_shown(self.order, len(self.draft) > 1)
        self.render_rows()
        self.render_parts()
        self.render_bar()

    def show_part(self, key):
        """A world profile's Mods or Settings side."""
        self.parts.select(key)
        self.render_parts()

    def render_parts(self):
        two = self.kind == "world"
        set_shown(self.parts, two)
        set_shown(self.mods_part, self.kind == "mods" or two and self.parts.current == "mods")
        set_shown(self.settings_part, self.kind == "settings" or two and self.parts.current == "settings")
        if not self.holds_mods() or two and self.parts.current == "settings":
            self.state.hide()

    def render_settings(self):
        if self.kind == "mods" or (self.full is None and self.item is not None):
            return
        if self.settings_card is None:
            from .mods_kinds import SettingsCard
            self.settings_card = SettingsCard(self.kind, self.full.settings if self.full is not None else None,
                                              editable=self.mine)
            self.settings_card.changed.connect(self.changed)
            self.settings_card.changed.connect(self.mod_settings_section.refresh)
            self.settings_holder.addWidget(self.settings_card)
        self.mod_settings_section.refresh()

    def render_tools(self):
        for control in self.tool_buttons.values():
            self.tools.removeWidget(control)
            control.hide()
            control.deleteLater()
        self.tool_buttons = {}
        while self.tools.count():
            self.tools.takeAt(0)
        full = self.full
        if full is None:
            return
        entries = []
        usable = (full.kind != "mods" or bool(full.mods)) and not no_longer_shared(full)
        if full.mine:
            if usable:
                entries.append(("Use in a world", self.use_in_world, "primary", "Worlds"))
            entries += [("Share", self.share, "secondary", "share"),
                        ("History", self.history, "secondary", "history"),
                        ("Rename", self.rename, "secondary", "edit")]
            if full.takes_picture:
                entries.append((CHANGE_PICTURE if full.picture else CHOOSE_PICTURE, self.choose_picture, "secondary", "image"))
                if full.picture:
                    entries.append((REMOVE_PICTURE, self.remove_picture, "secondary", "Close"))
            if full.keeps_collection and full.mods:
                entries.append(("Steam collection", self.collection_link, "secondary", "Link"))
            entries.append(("Delete", self.delete, "ghost", "trash"))
        else:
            if full.following and full.changed:
                entries.append(("See what changed", self.what_changed, "primary", "swap"))
            from .mods_page import in_community
            community = None if full.following else in_community(self)
            if community is not None:   # the same as a press on its card
                entries.append(("Follow", lambda: community.model.follow(self.full, self.read_again), "primary", "Plus"))
            if usable:
                entries.append(("Use in a world", self.use_in_world, "secondary", "Worlds"))
            entries.append(("Save a copy", self.save_copy, "secondary", "Copy"))
            if full.following:
                entries.append(("Unfollow", self.unfollow, "ghost", None))
        def add(words, action, kind, glyph):
            control = button(words, lambda checked=False: action(), kind, glyph)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.tool_buttons[words] = control
            self.tools.addWidget(control)
        parting = entries.pop() if entries[-1][2] == "ghost" else None   # Delete or Unfollow: after all the others
        self.rare = []   # (words, button, icon) of what stands under More
        for entry in entries:
            add(*entry)
        for make in self.view.list_tools():   # Mods part B hook point (mods_page.list_tools)
            widget = make(self)
            if widget is not None:
                self.tool_buttons[widget.accessibleName() or widget.objectName() or str(id(widget))] = widget
                self.tools.addWidget(widget)
        if parting is not None:
            add(*parting)
        glyphs = {"History": "history", "Rename": "edit", CHOOSE_PICTURE: "image", CHANGE_PICTURE: "image",
                  REMOVE_PICTURE: "Close", "Steam collection": "Link", "Publish": "Upload",
                  "Unpublish": "Upload", "Delete": "trash", "Report": "Flag",
                  "Unfollow": "Close"}
        for words, glyph in glyphs.items():
            control = self.tool_buttons.get(words)
            if control is not None:
                self.tools.removeWidget(control)
                control.setParent(self)
                control.hide()
                self.rare.append((words, control, glyph))
        self.more = button("More", self.show_more, "secondary", "More")
        self.more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.more.setAccessibleName(f"More for {self.name}")
        if self.rare:
            self.tools.addWidget(self.more)
            self.tool_buttons["More"] = self.more

    def show_more(self):
        menu = PopMenu(self.more, name="listMore")
        self.menu = menu
        for words, control, glyph in self.rare:
            if words in ("Delete", "Unfollow") and not menu.isEmpty():
                menu.addSeparator()
            menu.addAction(icon(glyph, "secondary", 16), words, control.click)
        menu.open(align="left")

    def render_facts(self):
        """The one fact that needs something: a world of yours that still uses an older version of this list."""
        self.render_count()
        world = self.world_behind()
        behind = world is not None and world[2] is not None and world[2] < self.full.revision
        name = world[1] if world is not None else ""
        self.behind_words.set("Info", f"{name or 'A world of yours'} uses an older version of this list." if behind
                              else "", "warning")
        self.behind_link.setAccessibleName(f"{SEE_CHANGES} since the version {name or 'your world'} uses")
        self.fact_links = {SEE_CHANGES: self.behind_link} if behind else {}
        set_shown(self.behind, behind)

    def see_behind(self):
        world = self.world_behind()
        if world is not None:
            self.what_changed_for(world)

    def world_behind(self):
        """(world id, name, revision, sync) of a world known to use this list, the one furthest behind first;
        None when none is known (nothing is asked for it)."""
        if self.full is None or not hasattr(self.model, "worlds_using"):
            return None
        worlds = self.model.worlds_using(self.full.id)
        if not worlds:
            return None
        return min(worlds, key=lambda world: world[2] or 0)

    def what_changed_for(self, world):
        """What changed between the revision ``world`` uses and the newest, with Apply for its owner."""
        full = self.full
        if full is None:
            return
        world_id, _name, revision, _sync = world
        WhatChanged(self.window(), self.model, full, max(1, revision or 1), full.revision,
                    use_in_world=self.view.use_in_world, pictures=getattr(self.view, "pictures", None),
                    world_id=world_id, after=lambda: self.render_facts()).exec()

    def render_rows(self):
        wanted = {entry.id for entry in self.draft}
        for mod_id in [mod_id for mod_id in self.rows if mod_id not in wanted]:
            del self.rows[mod_id]   # the board takes the card away
        pictures = getattr(self.view, "pictures", None)
        self.maker.start([lambda entry=entry: self.make_card(entry, pictures) for entry in self.draft
                          if entry.id not in self.rows])
        self.show_board()
        self.get_all.refresh()
        self.render_statuses()
        set_shown(self.board, bool(self.draft))
        if not self.holds_mods():
            self.state.hide()
        elif not self.draft and (self.full is not None or self.item is None):
            if self.kind == "world":
                detail = "Add mods from the Workshop, or keep it settings and a map only." if self.mine else ""
            else:
                detail = "Add mods from the Workshop. A list needs at least one mod to be saved." if self.mine else ""
            what = "list" if self.kind == "mods" else "profile"
            self.state.set("Puzzle", f"No mods in this {what} yet", detail,
                           (("Add mods", self.toggle_search, "primary", "Plus"),) if self.mine else ())
            set_shown(self.state, (self.search is None or self.search.isHidden()) and self.parts.current == "mods")
        elif self.draft:
            self.state.hide()

    def make_card(self, entry, pictures):
        from .mods_list_settings import info_for, open_mod_settings
        editable = self.mine and self.holds_mods()
        act = {"details": self.open_details, "settings": lambda mod_id: open_mod_settings(self, self.entry(mod_id)),
               "retry": self.get_all.retry}
        if editable:
            act.update(switch=self.switch, move=self.shift, remove=self.remove_mod)
        info = info_for(entry.id)
        held = pictures.cached(entry.id, MemberCard.side, self.devicePixelRatioF()) if pictures is not None else None
        made = self.rows[entry.id] = MemberCard(entry.id, mod_name(entry), act, info is not None and bool(info.fields),
                                                held)
        made.on_picture = lambda: self.say_mod(made)   # the lookup that found its picture read its name and size too

    def say_mod(self, card_):
        entry, size = self.entry(card_.mod_id), self.size_of(card_.mod_id)
        card_.show_name(mod_name(entry))
        card_.set_facts(size_words(size).removesuffix(" download") if size else "", entry.id in self.newer_ids(),
                        entry.unavailable)

    def entry(self, mod_id):
        return next((entry for entry in self.draft if entry.id == mod_id), None) or ModEntry(mod_id, "")

    def show_board(self):
        """Every card there is, as the list stands now."""
        cards = []
        for index, entry in enumerate(self.draft):
            card_ = self.rows.get(entry.id)
            if card_ is None:
                break   # a long list's next cards come between two frames
            self.say_mod(card_)
            card_.set_on(entry.enabled)
            card_.set_place(index, len(self.draft))
            cards.append(card_)
        self.board.show_cards(cards)
        if not self.maker.left:   # one lookup for the whole list, once every card is there
            fill_pictures(self, getattr(self.view, "pictures", None), [card_ for card_ in cards if not card_.has_picture])
        self.render_statuses()

    def highlight_row(self, mod_id):
        """Mod Doctor's Show in list: scroll to ``mod_id``'s row and light it for a moment. Nothing moves."""
        while mod_id not in self.rows and self.maker.left:   # a long list still being made
            self.maker.next()
        row = self.rows.get(mod_id)
        if row is None:
            return False
        for other in self.rows.values():
            other.set_highlight(other is row)
        self.lit = mod_id
        self.show_part("mods")
        QTimer.singleShot(0, self, lambda: self.reveal_row(mod_id))
        QTimer.singleShot(HIGHLIGHT_MS, self, lambda: self.dim_row(mod_id))
        return True

    def reveal_row(self, mod_id):
        row = self.rows.get(mod_id)
        area = self.parentWidget()
        while area is not None and not hasattr(area, "ensureWidgetVisible"):
            area = area.parentWidget()
        if row is not None and area is not None and shiboken6.isValid(row):
            area.ensureWidgetVisible(row, 0, 96)

    def dim_row(self, mod_id):
        row = self.rows.get(mod_id)
        if self.lit == mod_id:
            self.lit = None
        if row is not None and shiboken6.isValid(row):
            row.set_highlight(False)

    lit = None   # the mod id of the card lit just now

    def render_statuses(self):
        """Each row's Download all word (Waiting, Downloading 40%, Ready, Failed): a light pass, no re-layout
        of the list."""
        for mod_id, row in self.rows.items():
            row.set_status(*self.get_all.status(mod_id))

    def dirty(self):
        from .mods_kinds import same_settings
        if self.full is None:
            return bool(self.draft) or (self.settings_card is not None
                                        and not same_settings(self.settings_now(), None))
        if self.mine and self.description_now() != self.full.description:
            return True
        if self.settings_card is not None:
            if not same_settings(self.settings_now(), self.full.settings):
                return True
        return tuple(self.draft) != tuple(self.full.mods)

    def can_save(self):
        return bool(self.draft) or self.kind != "mods"

    def render_bar(self):
        dirty = self.dirty()
        new = self.full is None
        if new:
            first = ("A new list. Add at least one mod, then save it." if self.kind == "mods" else
                     "A new profile. Fill in its settings, then save it.")
            self.bar_words.setText("Saving…" if self.saving else first)
            self.save.setText("Save list" if self.kind == "mods" else "Save profile")
        else:
            self.bar_words.setText("Saving…" if self.saving else "Changes not saved yet")
            self.save.setText("Save changes")
        self.save.setEnabled(self.can_save() and dirty and not self.saving)
        self.discard.setEnabled(dirty and not self.saving)
        set_shown(self.discard, not new)
        strip = getattr(self.view, "strip", None)
        set_shown(self.bar, strip is None and self.wants_bar())
        if strip is not None:
            strip.follow()

    def wants_bar(self):
        return self.mine and (self.full is None or self.dirty())

    # Editing ----------------------------------------------------------------------------------------------
    def index_of(self, mod_id):
        return next((index for index, entry in enumerate(self.draft) if entry.id == mod_id), None)

    def switch(self, mod_id, on):
        index = self.index_of(mod_id)
        if index is not None and self.draft[index].enabled != on:
            entry = self.draft[index]
            self.draft[index] = replace(entry, enabled=on)
            self.changed()

    def shift(self, mod_id, where):
        """More: a step earlier or later, or "first" and "last"."""
        index = self.index_of(mod_id)
        if index is not None:
            self.move_to(mod_id, {"first": 0, "last": len(self.draft)}.get(where) if isinstance(where, str)
                         else index + (where if where < 0 else where + 1))

    def move_to(self, mod_id, target):
        """Put ``mod_id`` at place ``target`` (0-based, in the order before the move): a drag's drop."""
        index = self.index_of(mod_id)
        if index is None:
            return False
        target = max(0, min(len(self.draft), target))
        if target in (index, index + 1):
            return False
        entry = self.draft.pop(index)
        self.draft.insert(target - 1 if target > index else target, entry)
        self.changed()
        return True

    def remove_mod(self, mod_id):
        index = self.index_of(mod_id)
        if index is not None:
            del self.draft[index]
            self.changed()

    def open_details(self, mod_id):
        """A card's Details: the mod's details sheet over the page (views/mod_sheet.py)."""
        entry = self.entry(mod_id)
        open_mod = getattr(self.view, "open_mod", None)
        if callable(open_mod):
            from ..workshop_search import WorkshopItem
            open_mod(WorkshopItem(entry.id, entry.label))

    def add_mod(self, item, needs=None):
        """Add a mod to the draft, with the mods it needs just above it (``needs`` from the details sheet, else
        its ``requires``, named from the search's results when they have them)."""
        if any(entry.id == item.id for entry in self.draft):
            return False
        if len(self.draft) >= MAX_MODS:
            self.note.set("Info", FULL)
            return False
        if needs is None:
            seen = {found.id: found for found in (getattr(getattr(self.search, "page", None), "items", ()) or ())}
            from ..workshop_search import WorkshopItem
            needs = [seen.get(mod_id) or WorkshopItem(mod_id, "") for mod_id in getattr(item, "requires", ()) or ()]
        held = {entry.id for entry in self.draft}
        fresh = [need for need in dict((need.id, need) for need in needs).values()
                 if need.id not in held and need.id != item.id][:max(0, MAX_MODS - len(self.draft) - 1)]
        for need in fresh:
            self.draft.append(ModEntry(need.id, (need.title or "")[:120]))
        self.draft.append(ModEntry(item.id, (item.title or "")[:120]))
        self.changed()
        if fresh:
            toast = getattr(self.view, "toast", None)
            if callable(toast):
                toast(f"Added {item.title or 'the mod'} and {plural(len(fresh), 'mod')} it needs",
                      "Not saved yet: press Save changes.")
        return True

    def changed(self):
        self.note.set("Info", "")
        self.read_on_pc()   # an added mod: its size and whether it is here (off the UI thread)
        self.render_count()
        set_shown(self.order, len(self.draft) > 1)
        self.render_rows()
        self.render_bar()
        if self.search is not None:
            self.search.refresh_added()

    def discard_changes(self):
        if self.full is not None:
            self.draft = list(self.full.mods)
            self.description.blockSignals(True)
            self.description.setPlainText(self.full.description)
            self.description.blockSignals(False)
            self.about_note.set("Alert", "")
            self.render_about()
            if self.settings_card is not None:
                self.settings_card.set_settings(self.full.settings)
            self.changed()

    def toggle_search(self):
        from .workshop_results import WorkshopResults
        if self.search is None:
            self.search = WorkshopResults(lambda mod_id: self.index_of(mod_id) is not None,
                                          pictures=getattr(self.view, "pictures", None), add_words="Add")
            self.search.add.connect(self.add_mod)
            self.search_holder.addWidget(self.search)
            self.search.hide()
        opening = self.search.isHidden()
        set_shown(self.search, opening)
        self.add.setText("Done adding" if opening else "Add mods")
        if opening:
            self.state.hide()
            self.search.field.setFocus()
        else:
            self.render_rows()

    # Saving -----------------------------------------------------------------------------------------------
    def save_changes(self):
        if self.saving or not self.can_save() or not self.dirty():
            return
        self.saving = True
        self.render_bar()
        new, sent = self.full is None, self.content()

        def saved(full):
            here = shiboken6.isValid(self)   # left meanwhile: the save is still said
            if here:
                self.saving = False
                self.take(full, sent=sent)   # what was changed since Save was pressed stays, not saved yet
            self.view.toast("List saved" if new else "Changes saved", full.name)
            self.view.lists_changed(("mine",))
            if here and self.leaving:
                self.leave()

        def failed(error):
            if not shiboken6.isValid(self):
                self.view.toast("Your changes weren’t saved", refusal_words(error) or self.model.words(error), "error")
                return
            self.saving = False
            self.render_bar()
            leaving, self.leaving = self.leaving, False
            self.leave_timer.stop()
            if error.code == "conflict":
                self.after_leaving = None
                self.conflict(error.revision)
                return
            if "no_links" in (error.code, error.reason):
                # A list in Community takes no links in its text (sharever.app's rule; private lists may)
                self.about_note.set("Alert", NO_LINKS, "warning")
            else:
                self.note.set("Alert", refusal_words(error) or self.model.words(error), "warning")
            if leaving:
                self.leave()   # the usual question

        settings = self.settings_now()
        if self.full is None:
            self.model.create_list(self.name, tuple(self.draft), saved, failed, kind=self.kind, settings=settings,
                                   description=self.description_now())
        else:
            self.model.save_list(self.full, saved, failed, mods=tuple(self.draft), settings=settings,
                                 description=self.description_now())

    def conflict(self, revision):
        dialog = ConflictDialog(self.window(), self, revision)
        dialog.exec()
        if dialog.choice == "newer":
            self.load()
        elif dialog.choice == "copy":
            mine = tuple(self.draft)

            def copied(full):
                self.view.toast("Copy saved", full.name)
                self.view.lists_changed(("mine",))
                if shiboken6.isValid(self):
                    self.load()

            self.model.create_list(f"{self.name} (my copy)"[:80], mine, copied,
                                   self.still(lambda error: self.note.set(
                                       "Alert", refusal_words(error) or self.model.words(error), "warning")),
                                   forked_from=self.full.id, kind=self.kind, settings=self.settings_now(),
                                   description=self.description_now())

    # Actions ----------------------------------------------------------------------------------------------
    def close_screen(self, _checked=False, then=None):
        """Back: asks first when something isn't saved. While a save is on its way it waits for the answer, then
        closes and does ``then`` (or asks, when the save failed or takes too long)."""
        if self.saving:
            self.after_leaving = then
            if not self.leaving:
                self.leaving = True
                self.leave_timer.start()
            self.note.set("Info", LEAVING)
            return False
        self.after_leaving = None
        return self.leave()

    def leave(self):
        then, self.after_leaving, self.leaving = self.after_leaving, None, False
        self.leave_timer.stop()
        if self.note.text.text() == LEAVING:
            self.note.set("Info", "")
        if self.mine and self.dirty() and not confirm(
                self.window(), "Leave without saving?", "Your changes to this list aren’t saved yet.",
                "Leave", destructive=True):
            return False
        self.closed.emit()
        if then is not None:
            then()
        return True

    def use_in_world(self):
        if self.full is not None:
            self.view.use_in_world(self.full)

    def share(self):
        from .mods_dialogs import ShareDialog
        if self.full is not None:
            ShareDialog(self.window(), self.model, self.full, self.view.toast, saved=self.shared).exec()

    def shared(self, full):
        if not shiboken6.isValid(self):
            return
        if isinstance(full, type(self.full)) and full != self.full:
            self.take(full)   # it may be newer than the version read here (a publish reads the list again)
        else:
            self.redraw()
        self.view.lists_changed(("mine",))

    def doctor_saved(self, full, sent=None):
        """Mod Doctor saved this list (``sent``: what the save was made from, as for ``take``) or read its newest
        version: this page shows that one, not the order from before the fix."""
        if shiboken6.isValid(self):
            self.take(full, sent=sent)
        self.view.lists_changed(("mine",))

    def history(self):
        if self.full is not None:
            HistoryDialog(self.window(), self).exec()

    def collection_link(self):
        from ..social import collection_refused
        from ..workshop_search import provider
        from .collection_link import CollectionLink
        full = self.full
        if full is None or not full.mine:
            return

        def send(number, done):
            def refused(error):
                done(collection_refused(error) or (LIST_GONE if error.code == "not_found" else self.model.words(error)))

            self.model.act("collection", lambda api: api.set_collection(full.id, number), lambda _ok: done(),
                           on_error=refused)

        def saved(number):
            if (shiboken6.isValid(self) and self.full is not None
                    and self.full.id == full.id):   # no new revision: your unsaved edits stay
                self.full = self.item = replace(self.full, collection_id=number)
                self.get_all.refresh()
            self.view.toast("Link saved" if number else "Link removed",
                            "" if number else "The mods are opened in Steam one by one again.", "success")

        CollectionLink(self.window(), [(entry.id, entry.label) for entry in full.mods], full.collection_id,
                       provider(), send, saved).exec()

    # Its own picture --------------------------------------------------------------------------------------
    def render_picture(self):
        full = self.full
        self.picture.offer("" if full is None or not (full.mine and full.takes_picture)
                           else CHANGE_PICTURE if full.picture else CHOOSE_PICTURE)
        if full is not None and full.picture == self.picture.wanted and self.picture.source is not None:
            return
        if not list_pictures.shared().want(self.picture, self.model.api, full):
            self.picture.set_picture(None)

    def choose_picture(self):
        full = self.full
        if full is None or not full.mine or not full.takes_picture:
            return
        path = list_pictures.choose(self.window())
        if path:
            self.send_picture(full, lambda: list_pictures.prepare(path), full.picture)

    def remove_picture(self):
        if self.full is not None and self.full.picture:
            self.send_picture(self.full, lambda: None, self.full.picture)

    def send_picture(self, full, make, before, undone=False):
        """``make()``: the new picture's bytes, or None for none. ``before``: the one it had, for Undo."""
        store = list_pictures.shared()

        def call(api):
            try:
                data = make()
            except ValueError as error:
                return None, None, str(error)
            now = api.set_picture(full.id, data)
            if data is not None:
                store.save(now.picture or "", data)
            return now, list_pictures.decoded(data), ""

        def done(answer):
            now, image, problem = answer
            if problem:
                self.view.toast("The picture wasn’t changed", problem, "warning")
                return
            if now.picture and image is not None:
                store.put(now.picture, image)
            if shiboken6.isValid(self) and self.full is not None and self.full.id == full.id:   # unsaved edits stay
                self.full = self.item = replace(self.full, picture=now.picture)
                self.redraw()
            if not undone:
                back = ("Undo", lambda: self.send_picture(full, lambda: store.kept_before(before), None, True))
                self.view.toast("Picture changed" if now.picture else "Picture removed", full.name, "success", back)

        def refused(error):
            words = NO_PICTURE if error.code == "forbidden" else (
                LIST_GONE if error.code == "not_found" else self.model.words(error))
            self.view.toast("The picture wasn’t changed", words, "warning")

        self.model.act("picture", call, done, on_error=refused)

    def rename(self):
        from .mods_dialogs import NameDialog
        if self.full is None:
            return
        name = NameDialog.ask(self.window(), "Rename the list", "Rename", self.full.name,
                              public=self.full.visibility == "public")
        if not name or name == self.full.name:
            return

        old = self.full

        def done(full):
            if shiboken6.isValid(self):   # unsaved mods, settings and description stay
                self.take(full, sent=(tuple(old.mods), old.settings, old.description))
            self.view.lists_changed(("mine",))

        self.model.save_list(old, done, self.still(self.failed_action), name=name)

    def failed_action(self, error):
        if error.code == "conflict":
            self.conflict(error.revision)
        else:
            self.note.set("Alert", self.model.words(error), "warning")

    def delete(self):
        if self.full is None:
            return
        from .mods_page import delete_words
        if confirm(self.window(), f"Delete {self.full.name}?", delete_words(self.full), "Delete", destructive=True):
            name = self.full.name
            gone = self.still(lambda: self.closed.emit())
            self.model.delete(self.full, lambda: (self.view.toast("List deleted", name), gone()))

    def save_copy(self):
        if self.full is not None:
            self.model.save_copy(full=self.full, then=lambda: self.view.toast("Copy saved", self.full.name))

    def unfollow(self):
        if self.full is not None and confirm(self.window(), f"Unfollow {self.full.name}?",
                                             "You stop seeing its new versions. Worlds that use it keep their mods.",
                                             "Unfollow"):
            self.model.unfollow(self.full, then=self.still(lambda: self.closed.emit()))

    def what_changed(self):
        full = self.full
        if full is None:
            return
        old = full.seen_revision if full.seen_revision and full.seen_revision < full.revision else full.revision - 1
        WhatChanged(self.window(), self.model, full, max(1, old), full.revision, seen=full.following,
                    use_in_world=self.view.use_in_world,
                    after=lambda: (self.view.lists_changed(("following",)), self.load()),
                    pictures=getattr(self.view, "pictures", None)).exec()


class ListPicture(RedTile):
    """The list's picture on its own page. On a list of yours a press changes it, and it says so."""

    pressed = Signal()

    def __init__(self, glyph, side):
        super().__init__(glyph, side)
        self.words = ""
        self.lit = False

    def offer(self, words):
        """``words``: what a press does, "" for nothing (somebody else's list)."""
        if words != self.words:
            self.words = words
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not words)
            self.setCursor(Qt.CursorShape.PointingHandCursor if words else Qt.CursorShape.ArrowCursor)
            self.setAccessibleName(words)
            self.update()

    def enterEvent(self, event):   # noqa: N802
        super().enterEvent(event)
        self.lit = True
        self.update()

    def leaveEvent(self, event):   # noqa: N802
        super().leaveEvent(event)
        self.lit = False
        self.update()

    def mouseReleaseEvent(self, event):   # noqa: N802
        if self.words and event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.pressed.emit()

    def paint_over(self, painter):
        if self.words and (self.lit or self.source is None):   # More says it too
            whole, foot = QPainterPath(), QPainterPath()
            whole.addRoundedRect(QRectF(self.rect()), 18, 18)
            strip = QRectF(0, self.height() - 27, self.width(), 27)
            foot.addRect(strip)
            painter.fillPath(whole.intersected(foot), QColor(9, 9, 11, 200))
            painter.setFont(font("small", self.font()))
            painter.setPen(QColor("#F5F5F7"))
            painter.drawText(strip.adjusted(0, 0, 0, -1), Qt.AlignmentFlag.AlignCenter,
                             "Change" if self.source is not None else "Add picture")


class WhatChanged(Dialog):
    """What changed in a list between two revisions (board M09): who saved it and when (when sharever.app says),
    each mod added (with its size, when known), removed, moved or turned off, with its place. When one of your
    worlds uses the older revision, a box says so (and what it downloads), with Not now and Apply to the world,
    which opens Use in a world for it with its preview. ``seen``: closing it marks the newer revision seen (a
    list you follow)."""

    def __init__(self, parent, model, item, old, new, seen=False, use_in_world=None, after=None, mine_now=None,
                 pictures=None, world_id=None):
        target = self.find_world(model, item, new, old, world_id) if mine_now is None and old < new else None
        name = target[1] if target is not None else None
        super().__init__(parent, f"What changed in {item.name}",
                         confirm=(f"Apply to {name}" if name else "Apply") if target else "Got it",
                         cancel="Not now" if target else None, header_icon="swap")
        self.model, self.item, self.old, self.new = model, item, old, new
        self.target = target
        self.seen, self.use, self.after = seen, use_in_world, after
        self.mine_now = mine_now   # the conflict: your unsaved mods, compared with the newer revision
        self.pictures = pictures   # mod_pictures.Pictures: each mod's Workshop picture
        self.shown = False
        # Which versions: in words only ("Saved by Bence today 14:02", once read), never their numbers
        self.detail.setText("" if mine_now is None else "The newer version next to your changes")
        self.detail.setVisible(mine_now is not None)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        self.body.addLayout(self.rows)
        self.status = NoteLine("Info", "Loading…")
        self.body.addWidget(self.status)
        self.world_box = None
        if self.target is not None:
            self.world_box, box = card(spacing=0, margins=(16, 12, 16, 12))
            line = QHBoxLayout()
            line.setSpacing(12)
            line.addWidget(IconTile("Worlds", 36), 0, Qt.AlignmentFlag.AlignVCenter)
            words = QVBoxLayout()
            words.setSpacing(2)
            self.world_title = label(f"{name or 'Your world'} uses an older version of this list",
                                     "row-title", wrap=True)
            self.world_line = label("", "small", wrap=True)
            words.addWidget(self.world_title)
            words.addWidget(self.world_line)
            line.addLayout(words, 1)
            box.addLayout(line)
            self.body.addWidget(self.world_box)
            self.confirm_button.setEnabled(False)   # once the newer revision is read
        self.world = None
        if use_in_world is not None and self.target is None:
            self.world = button("Use in a world", self.to_world, "secondary", "Worlds")
            self.actions.insertWidget(1, self.world)
            self.world.setEnabled(False)
        self.lines = []
        self.read()

    @staticmethod
    def find_world(model, item, new, old, world_id=None):
        """(world id, name, revision, sync) of your world that uses an older revision of ``item`` than ``new``
        (``world_id`` when given), else None. Only the world's owner may apply."""
        if not hasattr(model, "worlds_using"):
            return None
        for world in model.worlds_using(item.id):
            if (world_id is None or world[0] == world_id) and (world[2] or 0) < new and model.owns(world[0]):
                return world
        if world_id is not None and model.owns(world_id):
            return world_id, model.world_names().get(world_id), old, None
        return None

    def read(self):
        def got_new(newer):
            if self.mine_now is not None:
                return self.show_changes(newer.mods, self.mine_now, newer)

            def got_old(older):
                self.show_changes(older.mods, newer.mods, newer, older)

            if self.old == self.new:
                return self.show_changes(newer.mods, newer.mods, newer)
            self.model.get(self.item.id, got_old, self.not_kept, revision=self.old)

        self.model.get(self.item.id, got_new, self.failed, revision=self.new if self.mine_now is None else None)

    def not_kept(self, error):
        self.status.set("Info", NOT_KEPT if error.code == "not_found"
                        else self.model.words(error), "secondary")
        self.fit_later()

    def failed(self, error):
        self.status.set("Alert", self.model.words(error), "warning")
        self.fit_later()

    def settings_lines(self, older, newer):
        """[(file, key, words, what)] of the settings changed between two revisions of a profile."""
        if older is None or newer.kind == "mods":
            return []
        found = []
        before, after = older.settings, newer.settings
        for file_name, old_text, new_text in (
                ("GameUserSettings.ini", before.ini if before else "", after.ini if after else ""),
                ("Game.ini", before.game_ini if before else "", after.game_ini if after else "")):
            for key, old, new in ini_changes(old_text or "", new_text or ""):
                words, what = change_words(key, old, new)
                found.append((file_name, key, words, what))
        old_map, new_map = (before.map_id if before else None), (after.map_id if after else None)
        if old_map != new_map:
            found.insert(0, ("Map", "map", f"{old_map or 'none'} → {new_map or 'none'}", "Changed"))
        return found

    @staticmethod
    def saved_words(newer):
        """"saved by Bence today 14:02" when the revision carries who saved it and when (savedBy, savedAt); ""
        when it carries neither. Your own list says only when."""
        who = newer.saved_by if newer.saved_by and not newer.mine else None
        stamp = when(newer.saved_at) if newer.saved_at else ""
        if not who and not stamp:
            return ""
        return "saved" + (f" by {who}" if who else "") + (f" {stamp}" if stamp else "")

    def size_for(self, mod_id):
        size = self.model.mod_size(mod_id) if hasattr(self.model, "mod_size") else None
        return size if isinstance(size, int) and size > 0 else None

    def show_changes(self, old_mods, new_mods, newer, older=None):
        self.newer = newer
        found = changes(old_mods, new_mods)
        self.lines = found
        self.setting_changes = self.settings_lines(older, newer)
        if self.mine_now is None:
            saved = self.saved_words(newer)
            self.detail.setText(saved[:1].upper() + saved[1:])
            self.detail.setVisible(bool(saved))
        same = ("The mods are the same. Only its name or text changed." if newer.kind == "mods" else
                "Its mods and settings are the same. Only its name or text changed.")
        self.status.set("Info", "" if found or self.setting_changes else same)
        tiles = []
        self.row_words = []
        for index, (kind, entry, words) in enumerate(found[:40]):
            glyph, tone = CHANGE_LOOK[kind]
            if kind == "added" and self.size_for(entry.id):
                words = f"{words} · {bytes_words(self.size_for(entry.id))}"
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(2, 8, 2, 8)
            row.setSpacing(12)
            mark = label("", "small")
            from ..components import icon
            mark.setPixmap(icon(glyph, tone, 16).pixmap(16, 16))
            mark.setFixedWidth(18)
            row.addWidget(mark)
            tile = ModTile(entry.id, 32)
            tiles.append(tile)
            row.addWidget(tile)
            row.addWidget(label(mod_name(entry), "row-title", wrap=True), 1)
            row.addWidget(label(words, "small"))
            line.setAccessibleName(f"{mod_name(entry)}: {words}")
            self.row_words.append(words)
            self.rows.addWidget(line)
        fill_pictures(self, self.pictures, tiles)
        if len(found) > 40:
            self.rows.addWidget(label(f"and {len(found) - 40} more", "small"))
        for file_name, key, words, what in self.setting_changes[:40]:
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(2, 8, 2, 8)
            row.setSpacing(12)
            mark = label("", "small")
            from ..components import icon
            mark.setPixmap(icon("Settings", "secondary", 16).pixmap(16, 16))
            mark.setFixedWidth(18)
            row.addWidget(mark)
            row.addWidget(label(words, "row-title", wrap=True), 1)
            row.addWidget(label(f"{what} · {file_name}", "small"))
            line.setAccessibleName(f"{file_name}, {words}: {what}")
            self.rows.addWidget(line)
        if len(self.setting_changes) > 40:
            self.rows.addWidget(label(f"and {len(self.setting_changes) - 40} more settings", "small"))
        self.shown = True
        if self.world is not None:
            self.world.setEnabled(True)
        if self.target is not None:
            added = [entry.id for kind, entry, _words in found if kind == "added"]
            sizes = [self.size_for(mod_id) for mod_id in added]
            download = bytes_words(sum(sizes)) if added and all(sizes) else ""
            when_words = "at its next start" if newer.kind != "settings" else "from its next start"
            if newer.kind == "world" and not newer.mods:
                self.world_line.setText("Apply puts its settings in. The world keeps its mods.")
            else:
                self.world_line.setText(f"Apply moves it to the newer version {when_words}."
                                        + (f" {download} to download." if download else ""))
            self.confirm_button.setEnabled(True)
        self.fit_later()

    def fit_later(self):
        if self.isVisible():
            self.fit()

    def accept(self):
        if self.target is None:
            return super().accept()
        newer = getattr(self, "newer", None)
        if newer is None:
            return None
        self.done_reading()
        Dialog.accept(self)
        self.apply(newer)
        return None

    def apply(self, newer):
        """Apply to the world: Use in a world for it, with its preview (what changes and when), nothing before."""
        world_id, _name, _revision, sync = self.target
        toast = getattr(getattr(self.model, "ctx", None), "toast", None) or (lambda *_words: None)
        done = (lambda _world: self.after()) if self.after is not None else None
        if newer.kind == "mods":
            from .mods_dialogs import UseInWorld
            UseInWorld(self.parentWidget(), self.model, newer, toast, done=done, world_id=world_id,
                       sync=sync).exec()
        else:
            from .mods_kinds import UseProfileInWorld
            UseProfileInWorld(self.parentWidget(), self.model, newer, toast, done=done, world_id=world_id,
                              sync=sync).exec()

    def to_world(self):
        newer = getattr(self, "newer", None)
        self.done_reading()
        Dialog.accept(self)
        if newer is not None and self.use is not None:
            self.use(newer)

    def done_reading(self):
        if self.seen and self.shown:
            self.model.mark_seen(self.item, revision=self.new, then=self.after)
            self.seen = False

    def done(self, result):
        self.done_reading()
        super().done(result)


class ConflictDialog(Dialog):
    """Saving met a newer revision (board M10). Nothing is saved until you choose: the newer one (your edit is
    dropped), your edit as a copy, or a look at what changed first. Esc keeps editing."""

    def __init__(self, parent, screen, revision):
        newest = revision or (screen.full.revision + 1 if screen.full is not None else 1)
        super().__init__(parent, "This list changed meanwhile",
                         "A newer version was saved somewhere else while you were editing here. Your changes "
                         "are not saved yet.", confirm="Use the newer one", cancel=None, header_icon="swap")
        self.list_screen, self.revision, self.choice = screen, newest, None
        look = button("See what changed", self.look, "ghost", "swap")
        look.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.body.addWidget(look, 0, Qt.AlignmentFlag.AlignLeft)
        self.keep = button("Keep mine as a copy", self.keep_copy, "secondary", "Copy")
        self.actions.insertWidget(1, self.keep)

    def look(self):
        screen = self.list_screen
        WhatChanged(self, screen.model, screen.full, screen.full.revision, self.revision,
                    mine_now=tuple(screen.draft), pictures=getattr(screen.view, "pictures", None)).exec()

    def keep_copy(self):
        self.choice = "copy"
        Dialog.accept(self)

    def accept(self):
        self.choice = "newer"
        super().accept()


def keep_room(control, shown):
    """``control`` shown, or hidden with its room kept (a column of actions stays one column)."""
    policy = control.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    control.setSizePolicy(policy)
    control.setVisible(shown)


PILL_ROOM = 140   # px a world's pill gets in History, beside the row's two buttons


class HistoryDialog(Dialog):
    """A list's last versions (board M06): each with when it was saved ("Today 11:59", "20 Dec 18:02"; never a
    version number), a "Latest" pill on the newest, who saved it and what it changed ("+2 mods, 1 moved"), the
    worlds known to use it, and See what changed against the one before; for your own list Use this one,
    which saves that version's mods as a new revision (the newest stays in History). The summaries come from
    modlists/history in one call; on a server without it, from the revisions themselves, read one after another off
    the UI thread."""

    def __init__(self, parent, screen):
        full = screen.full
        super().__init__(parent, f"History of {full.name}", confirm="Close", cancel=None, header_icon="history",
                         why="A list keeps its last 20 versions.")
        self.list_screen, self.full = screen, full
        self.detail.show()
        self.buttons = {}
        self.summaries = {}           # revision -> its summary line
        self.titles = {}              # revision -> its title: when it was saved
        self.revisions = {full.revision: full}
        self.counted = {}             # revision -> mods_api.RevisionChange, from modlists/history
        model = screen.model
        used = {}
        for _world_id, name, revision, _sync in (model.worlds_using(full.id) if hasattr(model, "worlds_using")
                                                 else ()):
            used.setdefault(revision, []).append(name)
        first = max(1, full.revision - HISTORY_SHOWN + 1)
        for revision in range(full.revision, first - 1, -1):
            line = QWidget()
            words = QVBoxLayout()
            words.setSpacing(1)
            # Every row the same (22 Dec, shot 06: one row's buttons went under its words, left-aligned): the
            # buttons on the right beside the words; the title's pills go under the title when they need the room
            # (never a pill cut to "In Ragnarok Ti")
            title = label(self.title_words(revision), "row-title")
            self.titles[revision] = title
            top = SpillRow(spacing=8, room=lambda title=title: title.sizeHint().width(), tight=True)
            top.set_words(title)
            if revision == full.revision:
                top.addWidget(Pill("Latest", "neutral"))
            long_names = []           # a world's name too long for a pill beside the buttons: a line of its own
            for name in used.get(revision, ()):
                pill = Pill(f"In {name}" if name else "In a world", "success")
                if pill.sizeHint().width() > PILL_ROOM:
                    long_names.append(name)
                    pill.deleteLater()
                else:
                    top.addWidget(pill)
            words.addLayout(top)
            summary = label("", "small", wrap=True)
            summary.hide()
            words.addWidget(summary)
            self.summaries[revision] = summary
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 6, 0, 6)
            row.setSpacing(10)
            row.addLayout(words, 1)
            # The actions in one column on every row (22 Dec, shot 06: the newest row's See what changed sat
            # 134 px right of the others'): a row without one keeps its room, empty.
            look = button("See what changed", lambda checked=False, r=revision: self.look(r), "ghost", "swap")
            look.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(look)
            keep_room(look, revision > 1)
            if revision > 1:
                self.buttons[("look", revision)] = look
            if full.mine and first < full.revision:   # Use this one is on every row but the newest
                back = button("Use this one", lambda checked=False, r=revision: self.restore(r), "secondary",
                              "history")
                back.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                row.addWidget(back)
                keep_room(back, revision != full.revision)
                if revision != full.revision:
                    self.buttons[("use", revision)] = back
            self.body.addWidget(line)
            if long_names:
                self.body.addWidget(label("In " + ", ".join(long_names), "small", wrap=True))
        self.status = NoteLine("Info", "")
        self.body.addWidget(self.status)
        self.summarise(first)

    def summarise(self, first):
        """The shown revisions' summary lines: modlists/history in one call. A server without the route answers
        not_found (as it does for a list this account can't read): then each revision is read as before."""
        model = self.list_screen.model
        self.show_summary(self.full.revision)
        if self.full.revision == 1:   # "first version": nothing to ask
            return
        if not callable(getattr(model, "history", None)) or getattr(model, "history_missing", False):
            self.read_each(first)
            return

        def counted(found):
            if not shiboken6.isValid(self):   # the dialog closed before the answer came
                return
            self.counted = {entry.revision: entry for entry in found.revisions}
            for revision in self.summaries:
                self.show_summary(revision)

        def failed(error):
            if error.code == "not_found":
                self.read_each(first, route_unknown=True)

        model.history(self.full.id, counted, failed, limit=self.full.revision - first + 1)

    def read_each(self, first, route_unknown=False):
        """Read the shown revisions (and the one before the oldest) for their summary lines. After a not_found
        from modlists/history (``route_unknown``) a revision that reads means the route isn't on this server: it
        isn't asked again this session. A list that can't be read says so, as everywhere."""
        model = self.list_screen.model
        wanted = [revision for revision in range(self.full.revision - 1, max(1, first - 1) - 1, -1)][:HISTORY_READ]
        said = []

        def got(revision, found):
            if route_unknown:
                model.history_missing = True
            self.revisions[revision] = found
            self.show_summary(revision)
            self.show_summary(revision + 1)

        def failed(error):
            if route_unknown and not said and error.code == "not_found" and error.field != "revision":
                said.append(error)
                self.status.set("Alert", model.words(error), "warning")
                if self.isVisible():
                    self.fit()

        for revision in wanted:
            model.get(self.full.id, lambda found, r=revision: got(r, found), failed, revision=revision)

    def saved_at(self, revision):
        """When that version was saved, as sharever.app says it; None when it isn't known (yet)."""
        change, found = self.counted.get(revision), self.revisions.get(revision)
        if change is not None and change.saved_at:
            return change.saved_at
        if found is not None and found.saved_at:
            return found.saved_at
        return self.full.updated_at if revision == self.full.revision else None

    def title_words(self, revision):
        """A row's title: when that version was saved ("Today 11:59", "20 Dec 18:02"). While that isn't known,
        how many saves back it is ("2 saves earlier"). Never its number."""
        stamp = when(self.saved_at(revision), clock=True)
        if stamp:
            return stamp[:1].upper() + stamp[1:]
        back = self.full.revision - revision
        return f"{plural(back, 'save')} earlier" if back else "This version"

    def summary_words(self, revision):
        """"Saved by Bence · +2 mods, 1 moved": who saved that version (when sharever.app says; your own list
        says only what) and what it changed."""
        change = self.counted.get(revision)
        mine = self.full.mine
        if change is not None:
            if revision == 1:
                what = "first version"
            elif change.moved is None:   # the revision before isn't kept: only its count of mods is known
                what = ""
            else:
                what = count_summary(change)
            who = f"Saved by {change.saved_by}" if change.saved_by and not mine else ""
            return " · ".join(part for part in (who, what) if part)
        newer, older = self.revisions.get(revision), self.revisions.get(revision - 1)
        who = f"Saved by {newer.saved_by}" if newer is not None and newer.saved_by and not mine else ""
        if revision == 1:
            what = "first version"
        elif newer is None or older is None:
            what = ""
        else:
            from .mods_kinds import same_settings
            settings = newer.kind != "mods" and not same_settings(older.settings, newer.settings)
            what = change_summary(changes(older.mods, newer.mods), bool(settings))
        return " · ".join(part for part in (who, what) if part)

    def show_summary(self, revision):
        summary = self.summaries.get(revision)
        if summary is None or not shiboken6.isValid(summary):   # History closed before the answer came
            return
        title = self.titles.get(revision)
        if title is not None and shiboken6.isValid(title):
            title.setText(self.title_words(revision))
        words = self.summary_words(revision)
        summary.setText(words)
        set_shown(summary, bool(words))
        if self.isVisible():
            self.fit()

    def look(self, revision):
        WhatChanged(self, self.list_screen.model, self.full, revision - 1, revision,
                    pictures=getattr(self.list_screen.view, "pictures", None)).exec()

    def restore(self, revision):
        full = self.full
        stamp = when(self.saved_at(revision), clock=True)
        if not confirm(self, f"Go back to the version from {stamp}?" if stamp else "Go back to this version?",
                       "Its mods are saved as a new version. The current one stays in History."
                       + (" Your changes that aren’t saved yet are lost." if self.list_screen.dirty() else ""),
                       "Use this one"):
            return
        model = self.list_screen.model

        def got(old):
            def saved(newer):
                if shiboken6.isValid(self.list_screen):   # History or the list may be closed by now
                    self.list_screen.loaded_list(newer)
                self.list_screen.view.toast("Earlier version back", newer.name)
                self.list_screen.view.lists_changed(("mine",))
                if shiboken6.isValid(self):
                    self.accept()

            model.save_list(full, saved, self.failed, mods=old.mods, settings=old.settings)

        model.get(full.id, got, self.failed, revision=revision)

    def failed(self, error):
        if not shiboken6.isValid(self):
            return
        self.status.set("Alert", NOT_KEPT if error.code == "not_found" else
                        "This list changed meanwhile. Close History and open the list again." if
                        error.code == "conflict" else self.list_screen.model.words(error), "warning")
        if self.isVisible():
            self.fit()


__all__ = ["ConflictDialog", "HistoryDialog", "KIND_ICONS", "ListScreen", "WhatChanged"]
