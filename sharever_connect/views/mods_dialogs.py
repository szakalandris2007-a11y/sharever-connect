"""The Mods page's dialogs (Mods 0.5.0, part A, boards M02, M05–M07, M09): a mod's details, sharing a list,
entering a code, using a list in a world, naming a list and choosing which list gets a mod.

Each is the app's one Dialog look. Every call goes through ModsModel off the UI thread; a dialog shows the answer
in place (a line under the code, a choice that stays) and never closes on a failure."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from .. import workshop_search as ws
from ..background import read_later
from ..components import plain_tip
from ..components import MEDIUM, Dialog, IconTile, OneLine, Pill, button, card, confirm, icon, label, set_shown
from ..mods_api import MAX_MODS, ModEntry, normalize_code
from ..mods_moderation import link_problem, plain_text
from .mods_parts import KIND_ICONS, VISIBILITY, ChoiceRow, CodeField, NoteLine, list_line, plural

CODE_LINE = "Follow shows you new versions. A copy is yours to change. Neither changes a world by itself."
CODE_NOTE = "Typed in Connect. It is not a web link."
CODE_WORDS = {
    "not_found": ("No list has this code. Check it and type it again.", "error"),
    "network": ("Connect couldn’t reach Sharever. Check the connection and try again.", "warning"),
    "unauthorized": ("Sign in to your Sharever account to use a code.", "warning"),
}
SHARE_CHOICES = (("private", "Private", "Only you."),
                 ("friends", "Friends", "Your friends can find and follow it."),
                 ("link", "Anyone with the code", "Whoever types the code can open it."))
# A public list says "anyone can find it" once, on its Community row; this note only says how to change who sees
# it. The last words are held together (no-break spaces), so a narrow dialog never wraps a lone "it.".
PUBLIC_NOTE = "Take it out of Community to change who\u00a0sees\u00a0it."
COMMUNITY_OFF = "Not published. Publishing lets anyone find and follow\u00a0it."
COMMUNITY_ON = "Anyone can find and follow\u00a0it."
COMMUNITY_HIDDEN = "Out of Community while it is checked. It still works for you and your\u00a0followers."
PUBLISH_ASK = ("Anyone can find it, follow it and save a copy. Every mod in it must be on the Steam Workshop, and "
               "links aren’t allowed in its name or text. Up to 3 publishes a day and 10 lists in Community at "
               "once.")
NO_WORLDS = ("You don’t have a world to use it in yet. Make one under Worlds, or choose this list while making "
             "it.")
SYNC_CHOICES = (("follow", "Follow new versions",
                 "A new version goes in at the world’s next start. If it removes mods, you’re asked first."),
                ("pinned", "Keep this version", "This version stays, whatever changes later."))
ROW_TEXT = 300       # the most room a list's name takes in a choice row; a longer one ends in "…"
ROWS_HEIGHT = 300    # the most height the rows take; more lists scroll


def confirm(parent, title, detail, action, *, destructive=False, glyph=None):
    """The app's own confirm dialog (Cancel and ``action``), with ``glyph`` in its icon tile (board M06)."""
    return Dialog(parent, title, detail, confirm=action, destructive=destructive,
                  header_icon=glyph).exec() == Dialog.DialogCode.Accepted


def tries_words(error):
    minutes = max(1, round((getattr(error, "retry_after", None) or 600) / 60))
    return f"Too many tries. Try again in {plural(minutes, 'minute')}."


def copy_code(code, toast):
    QGuiApplication.clipboard().setText(code)
    toast("Code copied", f"{code[:5]} {code[5:]}: a friend enters it under Mods, Import.")


def elide_choice(control, text, room=ROW_TEXT):
    """``control`` (a button or radio) shows ``text`` cut to ``room`` px with "…"; its accessible name and
    tooltip keep the whole text, so a long list name never widens a dialog."""
    control.ensurePolished()
    control.setText(control.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, room))
    control.setAccessibleName(text)
    if control.text() != text:
        control.setToolTip(plain_tip(text))
    return control


def choice_rows(controls, most=ROWS_HEIGHT):
    """The choice rows in one scroll area as tall as they are, at most ``most`` px: every list stays reachable,
    however many there are."""
    holder = QWidget()
    holder.setObjectName("clearScroll")
    holder.setStyleSheet("QWidget#clearScroll { background: transparent; }")
    rows = QVBoxLayout(holder)
    rows.setContentsMargins(0, 0, 0, 0)
    rows.setSpacing(8)
    for control in controls:
        rows.addWidget(control)
    rows.addStretch()
    if holder.sizeHint().height() > most:   # it scrolls: the rows keep clear of the bar
        rows.setContentsMargins(0, 0, Dialog.SCROLL_ROOM, 0)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.viewport().setStyleSheet("QWidget#qt_scrollarea_viewport { background: transparent; }")
    scroll.setWidget(holder)
    scroll.setFixedHeight(min(most, holder.sizeHint().height()))
    return scroll


class NameDialog(Dialog):
    """A list's name: a new list's, or a new one for a list (Rename). A list in Community (``public``) can't have
    a link in its name (sharever.app's rule, 0078); every other list may."""

    def __init__(self, parent, title, action, start="", public=False):
        super().__init__(parent, title, confirm=action, header_icon="edit")
        self.public = public
        self.field = QLineEdit(start)
        self.field.setMaxLength(80)
        self.field.setPlaceholderText("For example Ragnarok weekend")
        self.field.setAccessibleName("The list’s name")
        self.field.textChanged.connect(self.check)
        self.field.returnPressed.connect(lambda: self.confirm_button.isEnabled() and self.accept())
        self.body.addWidget(self.field)
        self.count = label("", "small")
        self.body.addWidget(self.count, 0, Qt.AlignmentFlag.AlignRight)
        # A link in a Community list's name: said here, and Rename stays off until it is gone
        self.problem = label("", "warning-small", wrap=True)
        self.problem.hide()
        self.body.addWidget(self.problem)
        self.check()

    def check(self):
        text = self.field.text()
        self.count.setText(f"{len(text)} / 80")
        problem = link_problem(plain_text(text, 80)) if self.public else ""
        if problem != self.problem.text() or self.problem.isHidden() == bool(problem):
            self.problem.setText(problem)
            set_shown(self.problem, bool(problem))
            if self.isVisible():
                self.fit()
        self.confirm_button.setEnabled(bool(text.strip()) and not problem)

    def accept(self):
        if self.confirm_button.isEnabled():   # Enter on a name with a link does nothing
            super().accept()

    def name(self):
        return plain_text(self.field.text(), 80)

    def value(self):
        return self.name()

    @classmethod
    def ask(cls, parent, title, action, start="", public=False):
        dialog = cls(parent, title, action, start, public)
        return dialog.value() if dialog.exec() == Dialog.DialogCode.Accepted else None


# Each kind says what it holds in one plain line of its own
NEW_KINDS = (("mods", "Mod list", "Just the mods, in load order."),
             ("world", "World profile", "Mods, settings and map for a whole world."),
             ("settings", "Settings profile", "Game settings only, no mods."))
NEW_WORLD_ROW = "New world with this list"
NEW_WORLD_LINE = "You name the world and pick who plays. Everything else comes from it."


class NewListDialog(NameDialog):
    """A new list: its name and what it holds (a mod list, a world profile or a settings profile). ``ask`` gives
    (name, kind)."""

    def __init__(self, parent, title, action, start="", public=False):
        super().__init__(parent, title, action, start, public)
        self.kind = "mods"
        self.kinds = {}
        self.body.addWidget(label("WHAT IT HOLDS", "eyebrow"))
        for key, words, detail in NEW_KINDS:
            row = ChoiceRow(words, detail)
            row.picked.connect(lambda key=key: self.pick(key))
            self.kinds[key] = row
            self.body.addWidget(row)
        self.pick("mods")

    def pick(self, key):
        self.kind = key
        for name, row in self.kinds.items():
            row.setChecked(name == key)

    def value(self):
        return self.name(), self.kind


class AddToList(Dialog):
    """Which of your mod lists gets the mod."""

    def __init__(self, parent, lists):
        super().__init__(parent, "Add to which list?", confirm="Close", cancel=None, header_icon="Puzzle",
                         close_x=True)
        self.chosen = False
        self.choices = {}
        for item in lists:
            words = f"{item.name} · {plural(item.mod_count, 'mod')}"
            control = button(words, lambda checked=False, i=item: self.pick(i), "secondary", "Puzzle")
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            elide_choice(control, words)
            self.choices[item.id] = control
        if self.choices:
            self.rows = choice_rows(self.choices.values())
            self.body.addWidget(self.rows)

    def pick(self, item):
        self.chosen = item
        self.accept()

    @classmethod
    def choose(cls, parent, lists):
        dialog = cls(parent, lists)
        dialog.exec()
        return dialog.chosen


def ModDetail(parent, item, pictures=None, in_lists=(), on_add=None):   # noqa: N802 - the old dialog's name
    """A mod's details: the one details sheet (views/mod_sheet.py, board M02), under the old Details dialog's
    name. ``parent`` the page it covers; ``on_add(item)`` its Add to list."""
    from .mod_sheet import ModSheet, SheetActions
    held = list(in_lists)
    actions = SheetActions(add_to_list=(lambda found, _needs: on_add(found)) if on_add is not None else None,
                           in_lists=lambda _mod_id: held, pictures=pictures)
    return ModSheet(parent, item, actions)


class ShareDialog(Dialog):
    """Share a list (boards M05, M06): who sees it, its code as ten boxes with Copy and New code, and where it
    stands in Community. Changing who sees it saves the list at once; making it private or a new code asks
    first, saying what happens to the people who follow it."""

    community_row = None   # (dialog) -> widget: the Mods part C hook puts Publish / Unpublish here

    def __init__(self, parent, model, full, toast, saved=None):
        super().__init__(parent, f"Share {full.name}", confirm="Done", cancel=None, header_icon="share")
        self.model, self.full, self.toast, self.saved = model, full, toast, saved
        self.setMinimumWidth(MEDIUM)   # room for the code's ten boxes in their card
        self.code = full.share_code
        self.rows = {}
        for key, title, detail in SHARE_CHOICES:
            row = ChoiceRow(title, detail)
            row.picked.connect(lambda key=key: self.choose(key))
            self.rows[key] = row
            self.body.addWidget(row)
        self.public = NoteLine("Globe", PUBLIC_NOTE, "secondary")
        self.body.addWidget(self.public)
        self.code_card, box = card(spacing=10, margins=(16, 14, 16, 14))
        self.field = CodeField(self.code or "", read_only=True)
        box.addWidget(self.field, 0, Qt.AlignmentFlag.AlignLeft)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.copy = button("Copy", self.copy_code, "secondary", "Copy")
        self.new_code = button("New code", self.rotate, "secondary", "Refresh")
        for control in (self.copy, self.new_code):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            tools.addWidget(control)
        tools.addSpacing(4)
        tools.addWidget(label(CODE_NOTE, "small", wrap=True), 1)
        box.addLayout(tools)
        self.body.addWidget(self.code_card)
        self.status = NoteLine("Info", "")
        self.body.addWidget(self.status)
        make = type(self).community_row
        self.community = make(self) if callable(make) else self.default_community()
        if self.community is not None:
            self.body.addWidget(self.community)
        self.busy = False
        self.show_state()
        if self.full.visibility != "private" and not self.code:
            self.fetch_code()

    def default_community(self):
        """Where the list stands in Community (boards M05, M06): Publish, or Unpublish for a public list. Only
        the owner sees Share, so both are the owner's."""
        holder, box = card(spacing=0, margins=(16, 12, 16, 12))
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(IconTile("Upload", 36), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.community_title = label("Community", "row-title")
        self.community_line = label("", "small", wrap=True)
        words.addWidget(self.community_title)
        words.addWidget(self.community_line)
        row.addLayout(words, 1)
        self.publish = button("Publish", self.publish_list, "secondary", "Upload")
        self.unpublish = button("Unpublish", self.unpublish_list, "secondary", None)
        for control in (self.publish, self.unpublish):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.setAccessibleName(f"{control.text()}: {self.full.name}")
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        box.addLayout(row)
        return holder

    def show_community(self):
        full = self.full
        if getattr(self, "community_line", None) is None:
            return
        public, hidden = full.visibility == "public", full.hidden is not None
        from ..mods_moderation import short_date
        if hidden:
            title, line = "Under review", COMMUNITY_HIDDEN
        elif public:
            bits = [COMMUNITY_ON.rstrip(".")]
            if full.followers is not None:
                bits.append(plural(full.followers, "follower"))
            if short_date(full.published_at):
                bits.append(f"published {short_date(full.published_at)}")
            title, line = "In Community", " · ".join(bits) + ("" if len(bits) > 1 else ".")
        else:
            title, line = "Community", COMMUNITY_OFF
        self.community_title.setText(title)
        self.community_line.setText(line)
        usable = full.kind == "settings" or bool(full.mods) or bool(full.mod_count)
        set_shown(self.publish, not public and not hidden and usable)
        set_shown(self.unpublish, public and not hidden)
        self.publish.setEnabled(not self.busy)
        self.unpublish.setEnabled(not self.busy)

    def publish_list(self):
        if self.busy or self.full.visibility == "public":
            return
        if not confirm(self, f"Publish {self.full.name} to Community?", PUBLISH_ASK, "Publish", glyph="Upload"):
            return
        self.community_call(self.model.publish, "In Community")

    def unpublish_list(self):
        if self.busy or self.full.visibility != "public":
            return
        followers = self.full.followers or 0
        detail = ("It leaves the Community list. "
                  + (f"The {plural(followers, 'follower')} stay, and the code keeps working." if followers else
                     "The code keeps working."))
        if not confirm(self, "Take it out of Community?", detail, "Unpublish", glyph="Upload"):
            return
        self.community_call(self.model.unpublish, "Out of Community")

    def community_call(self, call, done_words):
        self.busy = True
        self.show_state()

        def done(now):
            self.busy = False
            if now is not None:
                self.full = now
                self.code = now.share_code or self.code
            self.status.set("Info", "")
            self.show_state()
            self.toast(done_words, self.full.name)
            if self.saved:
                self.saved(self.full)

        def failed(error):
            from .mods_community import publish_error
            self.busy = False
            if error.code == "not_found":   # deleted elsewhere: nothing is left to share, and it isn't in Community
                self.toast("List deleted already", f"{self.full.name} isn’t on Sharever any more.")
                self.reject()
                return
            names = {entry.id: entry.label for entry in self.full.mods if entry.label}
            self.status.set("Alert", publish_error(error, names), "warning")
            self.show_state()

        call(self.full, done, failed)

    def show_state(self):
        visibility = self.full.visibility
        public = visibility == "public"
        for key, row in self.rows.items():
            row.setChecked(key == (visibility if not public else "link"))
            row.setEnabled(not public and not self.busy)
        set_shown(self.public, public)
        shared = visibility != "private"
        set_shown(self.code_card, shared)
        self.field.setText(self.code or "")
        self.copy.setEnabled(bool(self.code) and not self.busy)
        self.new_code.setEnabled(bool(self.code) and not self.busy)
        self.show_community()
        self.fit_later()

    def fit_later(self):
        if self.isVisible():
            self.fit()

    def fetch_code(self, rotate=False):
        self.busy = True
        self.show_state()

        def got(answer):
            self.busy = False
            self.code, visibility = answer
            self.full = replace(self.full, share_code=self.code, visibility=visibility)
            self.show_state()
            if rotate:
                self.toast("New code made", "The old code stopped working. People who follow the list stay.")
            if self.saved:
                self.saved(self.full)

        def failed(error):
            self.busy = False
            self.status.set("Alert", self.model.words(error), "warning")
            self.show_state()

        self.model.share(self.full, got, rotate=rotate, on_error=failed)

    def choose(self, key):
        if self.busy or key == self.full.visibility:
            return
        followers = self.full.followers or 0
        if key == "private" and self.full.visibility != "private":
            who = (f"{plural(followers, 'follower')} see “No longer shared” and can save a copy. "
                   if followers else "The code stops opening it. ")
            if not confirm(self, "Make it private?", who + "Worlds that use the list keep their mods.",
                           "Make private", glyph="Lock"):
                self.show_state()
                return
        self.busy = True
        self.show_state()

        def done(saved):
            self.busy = False
            self.full = saved
            self.code = saved.share_code or self.code
            self.status.set("Info", "")
            self.show_state()
            if saved.visibility != "private" and not saved.share_code:
                self.fetch_code()
            if self.saved:
                self.saved(saved)

        def failed(error):
            self.busy = False
            words = ("This list changed meanwhile. Open it again to see the newest version."
                     if error.code == "conflict" else self.model.words(error))
            self.status.set("Alert", words, "warning")
            self.show_state()

        self.model.save_list(self.full, done, failed, visibility=key)

    def copy_code(self):
        if self.code:
            copy_code(self.code, self.toast)

    def rotate(self):
        if self.code and confirm(self, "Make a new code?",
                                 f"{self.code[:5]} {self.code[5:]} stops working at once. People who already "
                                 "follow the list stay.", "New code", glyph="Refresh"):
            self.fetch_code(rotate=True)


def replace(item, **changes):
    from dataclasses import replace as swap
    return swap(item, **changes)


class CodeDialog(Dialog):
    """Enter a code (board M07): ten letters and digits typed into ten boxes (spaces and dashes are fine), the
    list it opens, then Follow, Save a copy or Use in a world. A wrong code or too many tries says so under the
    boxes."""

    def __init__(self, parent, model, toast, use_in_world=None):
        super().__init__(parent, "Enter a code", confirm="Close", cancel=None, header_icon="Link", close_x=True)
        self.model, self.toast, self.use_in_world = model, toast, use_in_world
        self.setMinimumWidth(MEDIUM)   # room for the ten boxes and the three buttons
        self.found = None
        self.field = CodeField()
        self.field.textChanged.connect(self.typed)
        self.field.returnPressed.connect(self.look_up)
        self.body.addWidget(self.field, 0, Qt.AlignmentFlag.AlignLeft)
        self.note = NoteLine("Alert", "")
        self.body.addWidget(self.note)
        self.result, result = card(spacing=0, margins=(14, 12, 14, 12))
        line = QHBoxLayout()
        line.setSpacing(12)
        self.result_tile = IconTile("Puzzle", 40)
        line.addWidget(self.result_tile, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.result_name = OneLine("", "row-title")
        self.result_line = OneLine("", "small")
        words.addWidget(self.result_name)
        words.addWidget(self.result_line)
        line.addLayout(words, 1)
        result.addLayout(line)
        self.result.hide()
        self.body.addWidget(self.result)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.follow = button("Follow", self.do_follow, "primary", "Users")
        self.copy = button("Save a copy", self.do_copy, "secondary", "Copy")
        self.world = button("Use in a world", self.do_world, "secondary", "Worlds")
        for control in (self.follow, self.copy, self.world):
            control.setEnabled(False)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            actions.addWidget(control)
        actions.addStretch()
        self.body.addLayout(actions)
        self.body.addWidget(label(CODE_LINE, "small", wrap=True))
        self.field.setFocus()

    def typed(self, text):
        code = normalize_code(text)
        self.field.set_tone(None)
        self.note.set("Alert", "")
        if code is None:
            self.show_list(None)
        elif self.found is None or self.found[0] != code:
            self.look_up()

    def look_up(self):
        code = normalize_code(self.field.text())
        if code is None:
            return
        self.model.preview(code, lambda found, code=code: self.show_list((code, found)),
                           on_error=lambda error, code=code: self.refused(code, error))

    def refused(self, code, error):
        if normalize_code(self.field.text()) != code:
            return   # typing went on
        self.show_list(None)
        if error.code == "rate_limited":
            words, tone = tries_words(error), "warning"
        else:
            words, tone = CODE_WORDS.get(error.code, (self.model.words(error), "warning"))
        self.field.set_tone(tone)
        self.note.set("Alert" if tone == "error" else "Clock" if error.code == "rate_limited" else "Info", words,
                      tone)
        self.fit_later()

    def fit_later(self):
        if self.isVisible():
            self.fit()

    def show_list(self, found):
        self.found = found
        item = found[1] if found else None
        set_shown(self.result, item is not None)
        if item is not None:
            self.result_tile.setPixmap(icon(KIND_ICONS.get(item.kind, "Puzzle"), "accentHighlight", 16).pixmap(16, 16))
            self.result_name.setText(item.name)
            self.result_line.setText(list_line(item, item.mods))
            if item.mine:
                self.note.set("Info", "This is your own list.", "secondary")
        self.follow.setText("Following" if item is not None and item.following else "Follow")
        self.follow.setEnabled(item is not None and not item.mine and not item.following)
        self.copy.setEnabled(item is not None)
        self.world.setEnabled(item is not None and (item.kind != "mods" or bool(item.mods))
                              and self.use_in_world is not None)
        self.fit_later()

    def do_follow(self):
        if self.found:
            name = self.found[1].name
            self.model.follow(code=self.found[0], then=lambda: self.done_with("Following", name))

    def do_copy(self):
        if self.found:
            name = self.found[1].name
            self.model.save_copy(code=self.found[0], then=lambda: self.done_with("Copy saved", name))

    def do_world(self):
        if self.found and self.use_in_world is not None:
            item = self.found[1]
            self.accept()
            self.use_in_world(item)

    def done_with(self, title, name):
        self.toast(title, name)
        self.accept()


def use_words(world):
    """The button's words for a chosen (id, name): the world by name, unless that's too long for a button beside
    Cancel (its row, just above, says it whole)."""
    return f"Use in {world[1]}" if len(world[1]) <= 32 else "Use in this world"


class UseInWorld(Dialog):
    """Use a list in one of your worlds (boards M04, M09): which world, whether it follows the list's new
    versions or keeps this one, and what changes and when, before anything is done. Then the world's mods
    become the list's (worlds/update at its revision) and the world is linked to the list (worlds/modlist)."""

    def __init__(self, parent, model, full, toast, done=None, world_id=None, sync=None, new_world=None):
        """``world_id`` and ``sync``: the world (and its link's way) chosen already (What changed's Apply).
        ``new_world(list)``: opens New world with the list in (build26): then "New world with this list" is the
        first choice, and the only one while you have no world."""
        worlds = model.worlds()
        wanted_world = world_id
        can_make = callable(new_world)
        super().__init__(parent, f"Use {full.name} in a world", confirm="Use in a world",
                         cancel="Cancel" if worlds or can_make else None, header_icon="Worlds",
                         close_x=not worlds and not can_make)
        self.model, self.full, self.toast, self.after = model, full, toast, done
        self.worlds = worlds
        self.new_world, self.new_row = new_world, None
        self.world_rows, self.sync_rows = {}, {}
        if not worlds and not can_make:
            self.body.addWidget(label(NO_WORLDS, "muted", wrap=True))
            return
        self.body.addWidget(label("WORLD", "eyebrow"))
        if can_make:
            self.new_row = ChoiceRow(NEW_WORLD_ROW, NEW_WORLD_LINE)
            self.new_row.picked.connect(self.show_what)
            self.body.addWidget(self.new_row)
        if not worlds:
            self.sync = "follow"
            self.new_row.setChecked(True)
            self.confirm_button.setText(NEW_WORLD_ROW)
            return
        for world_id, name in worlds[:8]:
            row = ChoiceRow(name)
            row.picked.connect(self.show_what)
            self.world_rows[world_id] = row
            self.body.addWidget(row)
        self.body.addSpacing(4)
        self.body.addWidget(label("NEW VERSIONS", "eyebrow"))
        for key, title, detail in SYNC_CHOICES:
            row = ChoiceRow(title, detail.format(revision=full.revision))
            row.setAutoExclusive(False)
            row.picked.connect(lambda key=key: self.pick_sync(key))
            self.sync_rows[key] = row
            self.body.addWidget(row)
        # Someone else's list starts on Keep this version: its owner's later changes never reach the world
        # unless the player chooses Follow new versions himself.
        default = "follow" if getattr(full, "mine", True) is not False else "pinned"
        self.pick_sync(sync if sync in self.sync_rows else default)
        # What changes stands just above the buttons, outside what scrolls: always in view before the red button
        self.what = QWidget()
        box = QVBoxLayout(self.what)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self.what_line = NoteLine("Puzzle", "")
        self.when_line = NoteLine("Clock", "")
        box.addWidget(self.what_line)
        box.addWidget(self.when_line)
        self.status = NoteLine("Alert", "")
        box.addWidget(self.status)
        self.layout().insertWidget(self.layout().indexOf(self.actions) - 1, self.what)
        if wanted_world in self.world_rows:
            self.world_rows[wanted_world].setChecked(True)
        elif len(worlds) == 1 and self.new_row is None:
            next(iter(self.world_rows.values())).setChecked(True)
        self.show_what()

    def pick_sync(self, key):
        for name, row in self.sync_rows.items():
            row.setChecked(name == key)
        self.sync = key

    def chosen(self):
        for world_id, row in self.world_rows.items():
            if row.isChecked():
                return world_id, dict(self.worlds)[world_id]
        return None

    def making(self):
        """New world with this list is the choice."""
        return self.new_row is not None and self.new_row.isChecked()

    def show_what(self):
        if self.making():
            # A new world has nothing to change yet, and New world asks about new versions itself
            for row in self.sync_rows.values():
                row.setEnabled(False)
            if getattr(self, "what", None) is not None:
                set_shown(self.what, False)
            self.confirm_button.setEnabled(True)
            self.confirm_button.setText(NEW_WORLD_ROW)
            if self.isVisible():
                self.fit()
            return
        for row in self.sync_rows.values():
            row.setEnabled(True)
        set_shown(self.what, True)
        chosen = self.chosen()
        name = chosen[1] if chosen else "The world"
        self.what_line.set("Puzzle", f"{name} gets this list’s {plural(len(self.full.mods), 'mod')} in place of its "
                                     "own.")
        self.when_line.set("Clock", "From the world’s next start. Friends download new mods when they join.")
        self.confirm_button.setEnabled(chosen is not None)
        self.confirm_button.setText(use_words(chosen) if chosen else "Use in a world")
        if self.isVisible():
            self.fit()

    def accept(self):
        if self.making():
            Dialog.accept(self)
            self.new_world(self.full)
            return
        chosen = self.chosen()
        if not self.worlds:
            return super().accept()
        if chosen is None:
            return
        self.confirm_button.setEnabled(False)
        world_id, name = chosen

        def finished(_answer):
            self.toast("Mods set", f"{name} uses {self.full.name}. It applies at the world’s next start.")
            Dialog.accept(self)
            if self.after:
                self.after(world_id)

        def failed(words):
            self.status.set("Alert", words, "warning")
            self.confirm_button.setEnabled(True)
            if self.isVisible():
                self.fit()

        agreed = set()   # the mods he said may go: a world read once more asks only about another one

        def ask(goes):
            from .builder_changes import ask_world_removal
            if not agreed.issuperset(goes):
                if ask_world_removal(self, name, goes) != "remove":
                    return False
                agreed.update(goes)
            return True

        self.model.use_in_world(world_id, self.full, self.sync, finished, failed, ask=ask)


# Import (board M03) ---------------------------------------------------------------------------------------------
IMPORT_CHOICES = (("ids", "Workshop IDs or links", "Paste one or more. Each becomes a mod in the list."),
                  ("collection", "A Steam Collection", "Paste the collection’s link or ID. It must be public."),
                  ("file", "A ZIP, INI files or a Connect profile",
                   "A server’s settings ZIP, Game.ini or GameUserSettings.ini, or a sharever.world file."))
IMPORT_WORDS = {
    "no_ids": "No Workshop IDs or links in that. Paste a link like steamcommunity.com/sharedfiles/filedetails/?id=…",
    "no_collection": "Connect couldn’t read that collection. Check that it is public, then try again.",
    "no_collections": "Steam Collections open once Sharever’s Workshop search is on. Paste the mods’ links "
                      "instead.",
    "empty_collection": "That collection has no ARK mods in it.",
    "no_file": "Choose a file first.",
}
IMPORT_NAME = {"ids": "Imported mods", "collection": "Steam Collection"}


def read_import(choice, text="", path="", provider=None):
    """Blocking (a worker thread). (name, kind, mods as ModEntry, Settings or None) from what Import was given,
    or raises ValueError with words for the player. Workshop names come from the Workshop search's lookup."""
    from ..ark_profiles import ImportProblem, workshop_ids
    if choice == "file":
        if not path:
            raise ValueError(IMPORT_WORDS["no_file"])
        from .mods_kinds import share_parts, share_problem
        from .profiles_view import read_file
        try:
            profile = read_file(path)
        except ImportProblem as error:
            raise ValueError(str(error)) from None
        except OSError:
            raise ValueError("Connect couldn’t read that file.") from None
        problem = share_problem(profile)
        if problem:
            raise ValueError(problem)
        kind, entries, settings = share_parts(profile)
        from pathlib import PurePath
        name = profile.name or PurePath(path).name.split(".")[0]
        return name, kind, entries, settings
    provider = provider or ws.provider()
    ids = workshop_ids(text)
    if not ids:
        raise ValueError(IMPORT_WORDS["no_ids"])
    if choice == "collection":
        collection = getattr(provider, "collection", None)
        if not callable(collection):
            raise ValueError(IMPORT_WORDS["no_collections"])
        found = collection(ids[0])
        if found is None:
            raise ValueError(IMPORT_WORDS["no_collection"])
        ids = list(dict.fromkeys(found))[:MAX_MODS]
        if not ids:
            raise ValueError(IMPORT_WORDS["empty_collection"])
    names = {}
    for start in range(0, len(ids), 50):
        try:
            names.update(provider.lookup(ids[start:start + 50]) or {})
        except Exception:   # noqa: BLE001 - no names: the list shows the Workshop items' numbers
            break
    entries = tuple(ModEntry(mod_id, str(names.get(mod_id) or "")[:120]) for mod_id in ids[:MAX_MODS])
    return IMPORT_NAME[choice], "mods", entries, None


class ImportDialog(Dialog):
    """Import a list (board M03): Workshop IDs or links, a Steam Collection, or a sharever.world file. It becomes
    a new private list in My lists, which ``opened(list)`` shows. Nothing is saved before Import."""

    def __init__(self, parent, model, toast, opened=None, provider=None, choose_file=None):
        super().__init__(parent, "Import a list", confirm="Import", header_icon="Download")
        self.model, self.toast, self.opened = model, toast, opened
        self.provider = provider
        self.choose_file = choose_file
        self.path = ""
        self.busy = False
        self.choice = "ids"
        self.rows = {}
        for key, title, detail in IMPORT_CHOICES:
            row = ChoiceRow(title, detail)
            row.picked.connect(lambda key=key: self.pick(key))
            self.rows[key] = row
            self.body.addWidget(row)
        from PySide6.QtWidgets import QPlainTextEdit
        self.text = QPlainTextEdit()
        self.text.setAccessibleName("Workshop IDs or links")
        self.text.setPlaceholderText("https://steamcommunity.com/sharedfiles/filedetails/?id=731604991")
        self.text.setFixedHeight(84)
        self.text.setTabChangesFocus(True)
        self.text.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.text.textChanged.connect(self.check)
        self.body.addWidget(self.text)
        files = QHBoxLayout()
        files.setSpacing(10)
        self.file_button = button("Choose a file", self.pick_file, "secondary", "Folder")
        self.file_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        files.addWidget(self.file_button)
        self.file_name = OneLine("", "small")
        files.addWidget(self.file_name, 1)
        self.files = QWidget()
        self.files.setLayout(files)
        self.body.addWidget(self.files)
        self.body.addWidget(label("NAME", "eyebrow"))
        self.name = QLineEdit()
        self.name.setMaxLength(80)
        self.name.setAccessibleName("The new list’s name")
        self.name.setPlaceholderText("For example Ragnarok weekend")
        self.body.addWidget(self.name)
        self.status = NoteLine("Alert", "")
        self.body.addWidget(self.status)
        self.pick("ids")

    def pick(self, key):
        self.choice = key
        for name, row in self.rows.items():
            row.setChecked(name == key)
        set_shown(self.text, key != "file")
        set_shown(self.files, key == "file")
        self.text.setAccessibleName("A Steam Collection’s link or ID" if key == "collection" else
                                    "Workshop IDs or links")
        self.status.set("Alert", "")
        self.check()
        if self.isVisible():
            self.fit()

    def pick_file(self):
        from .profiles_view import choose_file
        path = (self.choose_file or choose_file)(self)
        if path:
            from pathlib import PurePath
            self.path = str(path)
            self.file_name.setText(PurePath(self.path).name)
            self.check()

    def check(self):
        ready = bool(self.path) if self.choice == "file" else bool(self.text.toPlainText().strip())
        self.confirm_button.setEnabled(ready and not self.busy)

    def accept(self):
        if self.busy or not self.confirm_button.isEnabled():
            return
        self.busy = True
        self.check()
        self.status.set("Info", "Reading…", "secondary")
        choice, text, path, provider = self.choice, self.text.toPlainText(), self.path, self.provider

        def work():
            try:
                return read_import(choice, text, path, provider), None
            except ValueError as error:
                return None, str(error)

        read_later(self, "mods import", work, self.read)

    def read(self, answer):
        found, problem = answer
        if problem:
            return self.refused(problem)
        name, kind, entries, settings = found
        name = (self.name.text().strip() or name or "Imported list")[:80]
        self.model.create_list(name, entries, self.made, lambda error: self.refused(self.words(error)), kind=kind,
                               settings=settings)

    @staticmethod
    def words(error):
        from .mods_parts import refusal_words
        from .mods_page import error_text
        return refusal_words(error) or error_text(error)

    def refused(self, words):
        self.busy = False
        self.status.set("Alert", words, "warning")
        self.check()
        if self.isVisible():
            self.fit()

    def made(self, full):
        self.busy = False
        self.toast("Imported", f"{full.name}: {plural(len(full.mods), 'mod')}, private until you share it.")
        Dialog.accept(self)
        if self.opened is not None:
            self.opened(full)


__all__ = ["AddToList", "CodeDialog", "ImportDialog", "ModDetail", "NameDialog", "NewListDialog", "ShareDialog",
           "UseInWorld", "VISIBILITY", "read_import"]
