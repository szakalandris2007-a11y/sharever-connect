"""One list on the Mods page (Mods 0.5.0, part A, boards M04, M06, M09, M10): its mods in load order, what you
can do with it, and the dialogs about its versions: What changed, History and the save conflict.

Your own list is changed here and saved as a whole at the revision it was read at (modlists/save with
expectedRevision). When the list was saved somewhere else meanwhile, sharever.app answers 409 with the current
revision and the conflict dialog offers the newer one, your edit as a copy, or a look at what changed; nothing is
lost silently. A list you follow is read only: Save a copy makes one you can change."""

import shiboken6
from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget

from ..background import read_later
from ..components import (COLORS, Dialog, IconTile, OneLine, Pill, Skeleton, SpillRow, Toggle, button, card, confirm,
                          label, link_line, set_shown)
from ..mods_api import MAX_MODS, ModEntry, ini_pairs
from ..painting import ends_painters
from .mods_parts import (CHANGE_LOOK, KIND_ICONS, VISIBILITY, EmptyState, ModTile, NoteLine, badge, bytes_words,
                         change_summary, change_words, changes, count_summary, fill_pictures, ini_changes, mod_name,
                         no_longer_shared, plural, refusal_words, when)

FULL = f"A list holds {MAX_MODS} mods. Take one off to add another."
LOAD_ORDER = "Top loads first."
DRAG_ORDER = "Top loads first. Drag a row to change the order."
DESCRIPTION_MAX = 600   # modlists/save's description
NO_LINKS = "Links aren’t allowed in the text of a list in Community. Take the link out, then save."
HISTORY_READ = 11       # revisions History reads for its one-line summaries (the 10 shown and the one before)
NOT_KEPT = "That version isn’t kept any more: a list keeps its last 20 versions."
HISTORY_SHOWN = 10
HIGHLIGHT_MS = 2400     # how long Show in list lights a row


class DragHandle(QWidget):
    """The six dots a row is dragged by (board M04). The mouse only: Up and Down stay for the rest."""

    def __init__(self, row):
        super().__init__()
        self.row = row
        self.setFixedSize(16, 28)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName(f"Drag to move {mod_name(row.entry)}")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS.get("muted", "#8C8286")))
        for column in (5.0, 11.0):
            for line in (8.0, 14.0, 20.0):
                painter.drawEllipse(QPointF(column, line), 1.6, 1.6)
        painter.end()

    def mousePressEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.row.on_drag is not None:
            event.accept()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.row.on_drag("start", self.row, event.globalPosition())
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):   # noqa: N802
        if event.buttons() & Qt.MouseButton.LeftButton and self.row.on_drag is not None:
            event.accept()
            self.row.on_drag("move", self.row, event.globalPosition())
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.row.on_drag is not None:
            event.accept()
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.row.on_drag("drop", self.row, event.globalPosition())
            return
        super().mouseReleaseEvent(event)


class ModRow(QFrame):
    """One mod in a list: its place, picture (or the puzzle tile), name and size (its ID while the size isn't
    known), "Newer on Steam" when it is, Details (the mod's details sheet), and for your own list a drag handle,
    a switch, Up, Down and Remove."""

    def __init__(self, entry, editable, picture=None):
        super().__init__()
        self.entry = entry
        self.on_drag = None           # (what, row, global position): the list screen's drag
        self.setObjectName("modRow")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 8, 14, 8)
        row.setSpacing(12)
        self.handle = DragHandle(self)
        row.addWidget(self.handle, 0, Qt.AlignmentFlag.AlignVCenter)
        set_shown(self.handle, editable)
        self.place = label("", "small")
        self.place.setFixedWidth(26)
        self.place.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.place)
        self.tile = ModTile(entry.id, 40)
        self.tile.show_picture(picture)
        row.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.name = OneLine(mod_name(entry), "row-title")
        self.line = OneLine(f"ID {entry.id}", "small")
        words.addWidget(self.name)
        under = QHBoxLayout()
        under.setSpacing(10)
        under.addWidget(self.line)
        # Details sits under the name (a link): the row's buttons keep their room in a small window
        self.details = button("Details", None, "link", "Info")
        self.details.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.details.setAccessibleName(f"Details: {mod_name(entry)}")
        under.addWidget(self.details, 0, Qt.AlignmentFlag.AlignVCenter)
        # Download all (build26): what the run is doing with this mod, in words, and Try again when it failed
        self.status = label("", "small")
        self.retry = button("Try again", None, "link", "Refresh")
        self.retry.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.retry.setAccessibleName(f"Try again: {mod_name(entry)}")
        for widget in (self.status, self.retry):
            widget.hide()
            under.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        under.addStretch()
        words.addLayout(under)
        from .mods_list_settings import settings_button
        self.mod_settings = settings_button(entry, words)   # build26: the mod's form, or asking for one
        self.tile.on_picture = self.show_name   # its picture came from the lookup that also read its name
        row.addLayout(words, 1)
        self.switch = Toggle(f"{mod_name(entry)} on")
        self.switch.setChecked(entry.enabled)
        self.switch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.up = button("Up", None, "ghost", "Collapse")
        self.down = button("Down", None, "ghost", "Expand")
        self.remove = button("Remove", None, "ghost", "trash")
        for control in (self.up, self.down, self.remove):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.setAccessibleName(f"{control.text()}: {mod_name(entry)}")
        self.state = label("", "small")
        self.newer = Pill("Newer on Steam", "warning")
        self.newer.hide()
        row.addWidget(self.newer, 0, Qt.AlignmentFlag.AlignVCenter)
        for widget in (self.state, self.switch, self.up, self.down, self.remove):
            row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        for widget in (self.switch, self.up, self.down, self.remove):
            set_shown(widget, editable)
        set_shown(self.state, not editable and not entry.enabled)
        self.state.setText("Off")

    def show_name(self):
        """The name again: one saved without a name has it once Connect has read it (a lookup, Steam's details)."""
        name = mod_name(self.entry)
        if self.name.text() != name:
            self.name.setText(name)
            self.details.setAccessibleName(f"Details: {name}")
            self.switch.setAccessibleName(f"{name} on")

    def set_place(self, index, count):
        self.place.setText(str(index + 1))
        self.up.setEnabled(index > 0)
        self.down.setEnabled(index < count - 1)

    def set_facts(self, size, newer):
        """The mod's download size (bytes, or None) and whether Steam has a newer version than this PC's."""
        words = bytes_words(size)
        text = words or f"ID {self.entry.id}"
        if self.line.text() != text:
            self.line.setText(text)
        set_shown(self.newer, bool(newer))

    def set_highlight(self, on):
        """A calm light behind the row for a moment (Mod Doctor's Show in list): the frame only, no motion."""
        if bool(self.property("lit")) != bool(on):
            self.setProperty("lit", bool(on))
            self.setStyleSheet("QFrame#modRow { background: rgba(255, 255, 255, 0.07); border-radius: 10px; }"
                               if on else "")

    def set_status(self, words, tone="", retry=False):
        """Download all's word for this mod: Waiting, Downloading 40%, Ready or Failed (with Try again)."""
        from .mods_get_all import tone_colour
        if self.status.text() != words:
            self.status.setText(words)
            self.status.setAccessibleName(f"{mod_name(self.entry)}: {words}" if words else "")
        if self.status.property("tone") != tone:
            self.status.setProperty("tone", tone)
            colour = tone_colour(tone)
            self.status.setStyleSheet(f"color: {colour};" if colour else "")
        set_shown(self.status, bool(words))
        set_shown(self.retry, bool(retry))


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
        self.rows = {}                # mod id -> ModRow
        self.on_pc = None             # mod_sync.ListOnPc: the list's mods against this PC, once read
        self.on_pc_ids = None         # the mod ids that answer was read for
        self.drag = None              # (mod id, index it would go to) while a row is dragged
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        self.back = button(back_words, self.close_screen, "ghost", "Back")
        self.back.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        column.addWidget(self.back, 0, Qt.AlignmentFlag.AlignLeft)
        top = QHBoxLayout()
        top.setSpacing(12)
        # The name takes the row's room and stays on one line: a long one ends in "…" with the whole name on
        # hover (it is shown, only shortened), never folded a word per line beside the badge. Maximum: as wide
        # as its words, the badge right after it, and it gives way first when the row is short.
        self.title = OneLine(self.name, "title")
        self.title.setProperty("elides", True)   # a list's name: the whole of it on hover
        self.title.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        top.addWidget(self.title, 1, Qt.AlignmentFlag.AlignVCenter)
        self.pill = Pill("", "neutral")
        top.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch()
        from .mods_kinds import KindLine
        self.kind_line = KindLine(self.kind)
        top.addWidget(self.kind_line, 0, Qt.AlignmentFlag.AlignVCenter)
        column.addLayout(top)
        # The tools wrap onto a second line in a narrow window: seven in one row made the page 816 px wide, and
        # the window, which never scrolls across, cut its right edge (23 Dec, 1024x700: "Check list", "Add mods")
        from .mods_doctor import FlowLayout
        self.tools = FlowLayout(8)
        self.tool_buttons = {}
        column.addLayout(self.tools)
        self.facts, facts = card(spacing=0, margins=(0, 0, 0, 0))
        self.fact_row = QHBoxLayout()
        self.fact_row.setContentsMargins(0, 0, 0, 0)
        self.fact_row.setSpacing(0)
        facts.addLayout(self.fact_row)
        self.fact_cells = []
        self.fact_words, self.fact_links = [], {}   # (caption, value, detail) of each cell; its links by words
        column.addWidget(self.facts)
        self.about, about = card(spacing=6, margins=(20, 14, 20, 14))
        about_head = QHBoxLayout()
        about_head.addWidget(label("Description", "row-title"))
        about_head.addStretch()
        self.about_count = label("", "small")
        about_head.addWidget(self.about_count)
        about.addLayout(about_head)
        self.description = QPlainTextEdit()
        self.description.setAccessibleName("The list’s description")
        self.description.setPlaceholderText("What the list is for, in a line or two")
        self.description.setFixedHeight(64)
        self.description.setTabChangesFocus(True)
        self.description.setFocusPolicy(Qt.FocusPolicy.ClickFocus)   # no focus ring before a click
        self.description.textChanged.connect(self.description_typed)
        about.addWidget(self.description)
        self.about_text = label("", "body", wrap=True)
        about.addWidget(self.about_text)
        self.about_note = NoteLine("Alert", "")
        about.addWidget(self.about_note)
        column.addWidget(self.about)
        self.about.hide()
        self.settings_card = None     # a settings or world profile's settings (mods_kinds.SettingsCard)
        from .mods_list_settings import settings_link
        self.settings_link = settings_link(self)   # build26: "Settings for this list", a profile's only
        column.addWidget(self.settings_link, 0, Qt.AlignmentFlag.AlignLeft)
        self.settings_holder = QVBoxLayout()
        column.addLayout(self.settings_holder)
        from .mods_list_settings import ModSettingsSection
        self.mod_settings_section = ModSettingsSection(self)   # a settings profile's mods with values, each Edit
        column.addWidget(self.mod_settings_section)
        head = QHBoxLayout()
        head.setSpacing(10)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.count = label("", "section")
        words.addWidget(self.count)
        self.order = label(LOAD_ORDER, "small")
        words.addWidget(self.order)
        head.addLayout(words, 1)
        self.add = button("Add mods", self.toggle_search, "secondary", "Plus")
        self.add.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        head.addWidget(self.add, 0, Qt.AlignmentFlag.AlignBottom)
        column.addLayout(head)
        from .mods_get_all import GetAll
        self.get_all = GetAll(self, getattr(view, "ctx", None))   # Download all: the mods this PC still needs
        self.get_all.statuses.connect(self.render_statuses)
        column.addWidget(self.get_all)
        self.search = None            # the Workshop search, made on first Add mods
        self.search_holder = QVBoxLayout()
        column.addLayout(self.search_holder)
        self.note = NoteLine("Info", "")
        column.addWidget(self.note)
        self.skeleton = Skeleton(4, "Loading the list")
        column.addWidget(self.skeleton)
        self.state = EmptyState()
        self.state.hide()
        column.addWidget(self.state)
        self.list_card, self.list_box = card(spacing=0, margins=(6, 6, 6, 6))
        column.addWidget(self.list_card)
        self.drop_line = QFrame(self.list_card)   # where a dragged row lands: one line, moved, never a re-layout
        self.drop_line.setObjectName("dropLine")
        self.drop_line.setStyleSheet(f"QFrame#dropLine {{ background: {COLORS.get('accentHighlight', '#E5484D')}; "
                                     "border-radius: 1px; }")
        self.drop_line.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.drop_line.hide()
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

    def load(self, then=None):
        self.skeleton.show()
        self.state.hide()
        self.list_card.hide()

        def got(full):
            self.loaded_list(full)
            if then is not None:
                then(full)

        def failed(error):
            self.skeleton.hide()
            self.state.set("Alert", "This list couldn’t be read", self.model.words(error),
                           (("Try again", lambda: self.load(then), "primary", "Refresh"),))
            self.state.show()

        self.model.get(self.item.id, got, failed)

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
        self.render()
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
        set_shown(self.about, mine or bool(text))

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
            self.on_pc = found
            self.render_facts()
            self.render_count()
            self.render_rows()

        read_later(self, f"list on pc {id(self)}", work, done)

    def size_of(self, mod_id):
        if self.on_pc is not None and mod_id in self.on_pc.sizes:
            return self.on_pc.sizes[mod_id]
        return self.model.mod_size(mod_id) if hasattr(self.model, "mod_size") else None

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
        enabled = sum(1 for entry in self.draft if entry.enabled)
        size = bytes_words(self.total_size())
        self.count.setText(plural(len(self.draft), "mod") + (f" · {size}" if size else "")
                           + (f" · {enabled} on" if enabled != len(self.draft) else ""))

    def settings_now(self):
        """The settings as shown (a settings or world profile), else None."""
        return self.settings_card.value() if self.settings_card is not None else None

    def holds_mods(self):
        return self.kind in ("mods", "world")

    # Showing ----------------------------------------------------------------------------------------------
    def render(self):
        full = self.full
        self.title.setText(self.name)
        words, tone = badge(full) if full is not None else ("Not saved yet", "accent")
        self.pill.set(words, tone)
        set_shown(self.pill, bool(words))
        self.kind_line.set_kind(self.kind)
        self.render_tools()
        self.render_facts()
        self.render_about()
        self.render_settings()
        self.render_count()
        set_shown(self.count, self.holds_mods())
        set_shown(self.add, self.mine and self.holds_mods())
        self.order.setText(DRAG_ORDER if self.mine and len(self.draft) > 1 else LOAD_ORDER)
        set_shown(self.order, bool(self.draft))
        self.render_rows()
        self.render_bar()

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
                        ("Rename", self.rename, "secondary", "edit"),
                        ("Delete", self.delete, "ghost", "trash")]
        else:
            if full.following and full.changed:
                entries.append(("See what changed", self.what_changed, "primary", "swap"))
            if usable:
                entries.append(("Use in a world", self.use_in_world, "secondary", "Worlds"))
            entries.append(("Save a copy", self.save_copy, "secondary", "Copy"))
            if full.following:
                entries.append(("Unfollow", self.unfollow, "ghost", None))
        for words, action, kind, glyph in entries:
            control = button(words, lambda checked=False, a=action: a(), kind, glyph)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.tool_buttons[words] = control
            self.tools.addWidget(control)
        for make in self.view.list_tools():   # Mods part B hook point (mods_page.list_tools)
            widget = make(self)
            if widget is not None:
                self.tool_buttons[widget.accessibleName() or widget.objectName() or str(id(widget))] = widget
                self.tools.addWidget(widget)

    def render_facts(self):
        for cell in self.fact_cells:
            self.fact_row.removeWidget(cell)
            cell.hide()
            cell.deleteLater()
        self.fact_cells = []
        full = self.full
        if full is None:
            set_shown(self.facts, False)
            return
        # The list's version number is never shown: when it was saved, and how many times so far
        saved, saves = when(full.updated_at), plural(full.revision, "save")
        cells = [("This list", f"Saved {saved}", saves) if saved else ("This list", saves, "")]
        if full.mine:
            look = VISIBILITY.get(full.visibility, ("", "", ""))
            cells.append(("Who sees it", look[0], plural(full.followers or 0, "follower")))
        else:
            cells.append(("Made by", full.owner or "Someone", "You follow it" if full.following else ""))
            if full.following:
                cells.append(("You saw", "An older version" if full.changed else "The latest version",
                              "A newer version is available" if full.changed else ""))
        world = self.world_behind()
        if world is not None:   # board M04: the world that uses this list, and what it is behind on
            world_id, name, revision, _sync = world
            behind = revision is not None and revision < full.revision
            cells.append((f"In {name}" if name else "In a world",
                          "An older version" if behind else "The latest version" if revision == full.revision
                          else "Linked",
                          ("See what changed", lambda w=world: self.what_changed_for(w)) if behind else ""))
        on = sum(1 for entry in full.mods if entry.enabled)
        found = self.on_pc
        if full.kind != "settings" and found is not None and found.ready is not None and found.total:
            size = bytes_words(self.total_size())
            cells.append(("On this PC", f"{found.ready} of {found.total} ready", size))
        elif full.kind != "settings":
            cells.append(("Mods", plural(len(full.mods), "mod"), f"{on} on" if on != len(full.mods) else "All on"))
        if found is not None and found.newer:
            first_id, title, updated = found.newer[0]
            more = f" and {len(found.newer) - 1} more" if len(found.newer) > 1 else ""
            stamp = when(updated) if updated else ""
            name = title or f"Workshop item {first_id}"
            cells.append(("On Steam", plural(len(found.newer), "newer version"),
                          (f"{name} · {stamp}" if stamp and not more else f"{name}{more}"), "warning"))
        if full.kind != "mods":
            settings = full.settings
            lines = sum(1 for text in ((settings.ini, settings.game_ini) if settings else ()) for _pair in
                        ini_pairs(text))
            cells.append(("Settings", plural(lines, "line"), f"Map {settings.map_id}" if settings and settings.map_id
                          else ""))
        self.fact_words, self.fact_links = [], {}
        for caption, value, detail, *tone in cells:
            cell = QWidget()
            box = QVBoxLayout(cell)
            box.setContentsMargins(20, 14, 20, 14)
            box.setSpacing(2)
            box.addWidget(label(caption, "small"))
            box.addWidget(OneLine(value, "row-title"))
            if isinstance(detail, tuple):   # a link to act on (See what changed)
                # The sub-line's own font and place, in the link's look (22 Dec, shot 05: a button there was bigger,
                # lower and further right than the other cells' sub-lines)
                link = link_line(detail[0], lambda act=detail[1]: act(), role="small")
                link.setAccessibleName(f"{detail[0]}: {caption}")
                box.addWidget(link, 0, Qt.AlignmentFlag.AlignLeft)
                self.fact_links[detail[0]] = link
            elif detail:
                line = OneLine(detail, "small")
                if tone:
                    line.setProperty("tone", tone[0])
                box.addWidget(line)
            box.addStretch()
            self.fact_row.addWidget(cell, 1)
            self.fact_cells.append(cell)
            self.fact_words.append((caption, value, detail[0] if isinstance(detail, tuple) else detail))
        set_shown(self.facts, True)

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
        editable = self.mine and self.holds_mods()
        wanted = [entry.id for entry in self.draft]
        for mod_id in [mod_id for mod_id in self.rows if mod_id not in wanted]:
            row = self.rows.pop(mod_id)
            self.list_box.removeWidget(row)
            row.hide()
            row.deleteLater()
        pictures = getattr(self.view, "pictures", None)
        newer = self.newer_ids()
        for index, entry in enumerate(self.draft):
            row = self.rows.get(entry.id)
            if row is None or row.entry.label != entry.label:
                if row is not None:
                    self.list_box.removeWidget(row)
                    row.hide()
                    row.deleteLater()
                held = pictures.cached(entry.id, 40, self.devicePixelRatioF()) if pictures is not None else None
                row = ModRow(entry, editable, held)
                row.on_drag = self.dragged if editable else None
                row.switch.toggled.connect(lambda on, mod_id=entry.id: self.switch(mod_id, on))
                row.up.clicked.connect(lambda checked=False, mod_id=entry.id: self.move(mod_id, -1))
                row.down.clicked.connect(lambda checked=False, mod_id=entry.id: self.move(mod_id, 1))
                row.remove.clicked.connect(lambda checked=False, mod_id=entry.id: self.remove_mod(mod_id))
                row.details.clicked.connect(lambda checked=False, row=row: self.open_details(row.entry))
                from .mods_parts import RowClick   # a click anywhere on the row: its Details too
                row.row_click = RowClick(row, lambda row=row: self.open_details(row.entry))
                row.retry.clicked.connect(lambda checked=False, mod_id=entry.id: self.get_all.retry(mod_id))
                if row.mod_settings is not None:
                    from .mods_list_settings import open_mod_settings
                    row.mod_settings.clicked.connect(lambda checked=False, row=row: open_mod_settings(self, row.entry))
                self.rows[entry.id] = row
            if self.list_box.indexOf(row) != index:
                self.list_box.removeWidget(row)
                self.list_box.insertWidget(index, row)
            if row.switch.isChecked() != entry.enabled:
                row.switch.blockSignals(True)
                row.switch.setChecked(entry.enabled)
                row.switch.blockSignals(False)
            row.entry = entry
            row.set_place(index, len(self.draft))
            row.show_name()
            row.set_facts(self.size_of(entry.id), entry.id in newer)
            set_shown(row, True)
        self.get_all.refresh()
        self.render_statuses()
        fill_pictures(self, pictures, [row.tile for row in self.rows.values() if not row.tile.has_picture])
        set_shown(self.list_card, bool(self.draft))
        if not self.holds_mods():
            self.state.hide()
        elif not self.draft and (self.full is not None or self.item is None):
            if self.kind == "world":
                detail = "Add mods from the Workshop, or keep it settings and a map only." if self.mine else ""
            else:
                detail = "Add mods from the Workshop. A list needs at least one mod to be saved." if self.mine else ""
            self.state.set("Puzzle", "No mods in this list yet", detail,
                           (("Add mods", self.toggle_search, "primary", "Plus"),) if self.mine else ())
            set_shown(self.state, self.search is None or self.search.isHidden())
        elif self.draft:
            self.state.hide()

    def highlight_row(self, mod_id):
        """Mod Doctor's Show in list: scroll to ``mod_id``'s row and light it for a moment. Nothing moves."""
        row = self.rows.get(mod_id)
        if row is None:
            return False
        for other in self.rows.values():
            other.set_highlight(other is row)
        self.lit = mod_id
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

    lit = None   # the mod id of the row lit just now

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
        set_shown(self.bar, self.mine and (dirty or new))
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

    # Editing ----------------------------------------------------------------------------------------------
    def index_of(self, mod_id):
        return next((index for index, entry in enumerate(self.draft) if entry.id == mod_id), None)

    def switch(self, mod_id, on):
        index = self.index_of(mod_id)
        if index is not None and self.draft[index].enabled != on:
            entry = self.draft[index]
            self.draft[index] = ModEntry(entry.id, entry.label, on)
            self.changed()

    def move(self, mod_id, step):
        index = self.index_of(mod_id)
        if index is None or not 0 <= index + step < len(self.draft):
            return
        self.draft[index], self.draft[index + step] = self.draft[index + step], self.draft[index]
        self.changed()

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

    # Dragging a row (board M04): the row stays put, one line shows where it lands, the drop moves it once.
    def drop_index(self, global_point):
        """The place (0 … count) a row dropped at ``global_point`` goes to: before the first row whose middle
        is below the pointer."""
        y = self.list_card.mapFromGlobal(global_point.toPoint()).y()
        for index, entry in enumerate(self.draft):
            row = self.rows.get(entry.id)
            if row is not None and y < row.geometry().center().y():
                return index
        return len(self.draft)

    def show_drop_line(self, index):
        rows = [self.rows.get(entry.id) for entry in self.draft]
        if not rows or any(row is None for row in rows):
            return
        if index < len(rows):
            y = rows[index].geometry().top()
        else:
            y = rows[-1].geometry().bottom() + 1
        first = rows[0].geometry()
        self.drop_line.setGeometry(first.left() + 8, max(0, y - 1), max(0, first.width() - 16), 2)
        self.drop_line.raise_()
        self.drop_line.show()

    def dragged(self, what, row, global_point):
        mod_id = row.entry.id
        if what == "start":
            self.drag = (mod_id, self.index_of(mod_id))
            row.setProperty("dragging", True)
            return
        if self.drag is None or self.drag[0] != mod_id:
            return
        index = self.drop_index(global_point)
        if what == "move":
            if index != self.drag[1]:
                self.drag = (mod_id, index)
                self.show_drop_line(index)
            return
        self.drag = None
        row.setProperty("dragging", False)
        self.drop_line.hide()
        self.move_to(mod_id, index)

    def remove_mod(self, mod_id):
        index = self.index_of(mod_id)
        if index is not None:
            del self.draft[index]
            self.changed()

    def open_details(self, entry):
        """A row's Details: the mod's details sheet over the page (views/mod_sheet.py)."""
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
        self.order.setText(DRAG_ORDER if self.mine and len(self.draft) > 1 else LOAD_ORDER)
        set_shown(self.order, bool(self.draft))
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

        def saved(full):
            self.saving = False
            new = self.full is None
            self.loaded_list(full)
            self.view.toast("List saved" if new else "Changes saved", full.name)
            self.view.lists_changed(("mine",))

        def failed(error):
            self.saving = False
            self.render_bar()
            if error.code == "conflict":
                self.conflict(error.revision)
            elif "no_links" in (error.code, error.reason):
                # A list in Community takes no links in its text (sharever.app's rule; private lists may)
                self.about_note.set("Alert", NO_LINKS, "warning")
            else:
                self.note.set("Alert", refusal_words(error) or self.model.words(error), "warning")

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
            self.model.create_list(f"{self.name} (my copy)"[:80], mine,
                                   lambda full: (self.view.toast("Copy saved", full.name),
                                                 self.view.lists_changed(("mine",)), self.load()),
                                   lambda error: self.note.set("Alert", refusal_words(error) or self.model.words(error),
                                                               "warning"),
                                   forked_from=self.full.id, kind=self.kind, settings=self.settings_now())

    # Actions ----------------------------------------------------------------------------------------------
    def close_screen(self):
        if self.mine and self.dirty() and not self.saving and not confirm(
                self.window(), "Leave without saving?", "Your changes to this list aren’t saved yet.",
                "Leave", destructive=True):
            return False
        self.closed.emit()
        return True

    def use_in_world(self):
        if self.full is not None:
            self.view.use_in_world(self.full)

    def share(self):
        from .mods_dialogs import ShareDialog
        if self.full is not None:
            ShareDialog(self.window(), self.model, self.full, self.view.toast, saved=self.shared).exec()

    def shared(self, full):
        if full.revision != self.full.revision or full.visibility != self.full.visibility:
            self.full = full if isinstance(full, type(self.full)) else self.full
            self.item = self.full
        self.render()
        self.view.lists_changed(("mine",))

    def history(self):
        if self.full is not None:
            HistoryDialog(self.window(), self).exec()

    def rename(self):
        from .mods_dialogs import NameDialog
        if self.full is None:
            return
        name = NameDialog.ask(self.window(), "Rename the list", "Rename", self.full.name,
                              public=self.full.visibility == "public")
        if not name or name == self.full.name:
            return

        def done(full):
            self.loaded_list(full) if not self.dirty() else self.renamed(full)
            self.view.lists_changed(("mine",))

        self.model.save_list(self.full, done, lambda error: self.failed_action(error), name=name)

    def renamed(self, full):
        draft, settings, about = self.draft, self.settings_now(), self.description_now()
        self.loaded_list(full)
        self.draft = draft
        if settings is not None:
            self.settings_card.set_settings(settings, loaded=False)   # unsaved settings stay, like unsaved mods
        self.description.blockSignals(True)
        self.description.setPlainText(about)            # and so does an unsaved description
        self.description.blockSignals(False)
        self.changed()

    def failed_action(self, error):
        if error.code == "conflict":
            self.conflict(error.revision)
        else:
            self.note.set("Alert", self.model.words(error), "warning")

    def delete(self):
        if self.full is None:
            return
        followers = self.full.followers or 0
        detail = ("It’s gone for good. Worlds that use it keep their mods."
                  + (f" Its {plural(followers, 'follower')} see “No longer shared”." if followers else ""))
        if confirm(self.window(), f"Delete {self.full.name}?", detail, "Delete", destructive=True):
            name = self.full.name
            self.model.delete(self.full, lambda: (self.view.toast("List deleted", name), self.closed.emit()))

    def save_copy(self):
        if self.full is not None:
            self.model.save_copy(full=self.full, then=lambda: self.view.toast("Copy saved", self.full.name))

    def unfollow(self):
        if self.full is not None and confirm(self.window(), f"Unfollow {self.full.name}?",
                                             "You stop seeing its new versions. Worlds that use it keep their mods.",
                                             "Unfollow"):
            self.model.unfollow(self.full, then=self.closed.emit)

    def what_changed(self):
        full = self.full
        if full is None:
            return
        old = full.seen_revision if full.seen_revision and full.seen_revision < full.revision else full.revision - 1
        WhatChanged(self.window(), self.model, full, max(1, old), full.revision, seen=full.following,
                    use_in_world=self.view.use_in_world,
                    after=lambda: (self.view.lists_changed(("following",)), self.load()),
                    pictures=getattr(self.view, "pictures", None)).exec()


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

    def size(self, mod_id):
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
            if kind == "added" and self.size(entry.id):
                words = f"{words} · {bytes_words(self.size(entry.id))}"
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
            row.addWidget(OneLine(mod_name(entry), "row-title"), 1)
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
            row.addWidget(OneLine(words, "row-title"), 1)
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
            sizes = [self.size(mod_id) for mod_id in added]
            download = bytes_words(sum(sizes)) if added and all(sizes) else ""
            when_words = "at its next start" if newer.kind != "settings" else "from its next start"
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


class HistoryDialog(Dialog):
    """A list's last versions (board M06): each with when it was saved ("Today 11:59", "20 Dec 18:02"; never a
    version number), a "Latest" pill on the newest, who saved it and what it changed ("+2 mods, 1 moved"), the
    worlds known to use it, and See what changed against the one before; for your own list Use this one,
    which saves that version's mods as a new revision (the newest stays in History). The summaries come from
    modlists/history in one call; on a server without it, from the revisions themselves, read one after another off
    the UI thread."""

    def __init__(self, parent, screen):
        full = screen.full
        super().__init__(parent, f"History of {full.name}", confirm="Close", cancel=None, header_icon="history")
        self.list_screen, self.full = screen, full
        self.detail.setText("A list keeps its last 20 versions.")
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
            for name in used.get(revision, ()):
                top.addWidget(Pill(f"In {name}" if name else "In a world", "success"))
            words.addLayout(top)
            summary = OneLine("", "small")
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
                       "Its mods are saved as a new version. The current one stays in History.", "Use this one"):
            return
        model = self.list_screen.model

        def got(old):
            def saved(newer):
                self.list_screen.loaded_list(newer)
                self.list_screen.view.toast("Earlier version back", newer.name)
                self.list_screen.view.lists_changed(("mine",))
                self.accept()

            model.save_list(full, saved, self.failed, mods=old.mods, settings=old.settings)

        model.get(full.id, got, self.failed, revision=revision)

    def failed(self, error):
        self.status.set("Alert", NOT_KEPT if error.code == "not_found" else
                        "This list changed meanwhile. Close History and open the list again." if
                        error.code == "conflict" else self.list_screen.model.words(error), "warning")
        if self.isVisible():
            self.fit()


__all__ = ["ConflictDialog", "HistoryDialog", "KIND_ICONS", "ListScreen", "ModRow", "WhatChanged"]
