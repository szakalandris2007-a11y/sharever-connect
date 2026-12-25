"""The shortest way to a world from a list or a profile (build26): "Use in a world", "New world with this list".

One short sheet: the world's name (the list's name, ready to change), the map only when the list or profile has
none (the map pictures New world uses), who can play ("Only me" unless chosen otherwise) and Create. Everything
else comes from the list or profile and can be changed later on the world's page. "More options" opens the full
New world flow with the same things filled in.

Create goes through New world's own view (CreateWorldView.quick_create): the same request_body, the same link
to the list and the same answers as the three-step flow, so its rules hold here too (every mod with a label,
only settings sharever.app takes). Nothing is sent before Create.
"""

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QWidget

from ..components import Dialog, Toggle, button, hinted, label, set_shown
from .create_world import (ALREADY_CREATING, FRIENDS_CHOICE, MAP_NOTE, NAME_LIMIT, OFFLINE_TEXT, PAID_NOTE,
                           SOLO_CHOICE, appears_offline, clean_name, crews_of, name_problem)
from .mods_parts import ChoiceRow, NoteLine

TITLE = "New world"
FROM_WORDS = {"mods": "Mods from {name}.", "settings": "Settings from {name}.",
              "world": "Mods and settings from {name}."}
FRIENDS_LATER = "Invite them once it is made."
MORE_OPTIONS = "More options"
CREATE = "Create world"
WIDE = 660          # with the map pictures: three in a row
CREW_ROWS = 3       # crews offered as their own choice; more are under More options
FOLLOW = {"mods": "Follow updates to this list", "world": "Follow updates to this profile"}
FOLLOW_LINE = {"mods": "On: the world takes this list’s changes at its next start. Off: it keeps the mods it "
                       "has now.",
               "world": "On: the world takes this profile’s mod changes at its next start. Off: it keeps the "
                        "mods it has now."}
DRAFT_KEPT = "Your unfinished New world will be kept."
NOT_CREATED = "The world wasn’t created. Try again."
log = logging.getLogger(__name__)


def links(view, full):
    """True when the world made here is linked to ``full`` (worlds/modlist): it brings mods and the lists are
    sharever.app's. Only then is there anything to follow."""
    source = getattr(getattr(view, "mod_picker", None), "source", None)
    return full.kind in FOLLOW and bool(full.mods) and bool(getattr(source, "live", False))


def left_out_words(full):
    """" PvE isn’t in it: a new world gets it on.", for the switches a profile with settings doesn't name."""
    settings = getattr(full, "settings", None)
    if full.kind == "mods" or settings is None:
        return ""
    from .mods_kinds import read_settings
    from .settings_editor import SWITCHES, new_world_value
    named = read_settings(settings.ini, settings.game_ini)[0]
    out = ["PvE" if key == "serverPVE" else title for key, title, _words in SWITCHES if key not in named and new_world_value(key)]
    if not out:
        return ""
    return f" {' and '.join(out)} {'isn’t' if len(out) == 1 else 'aren’t'} in it: a new world gets " \
           f"{'it' if len(out) == 1 else 'them'} on."


def list_map(full):
    """The map name ("Ragnarok") a world profile brings, or "" when the list or profile has none."""
    from ..ark_worlds import MAPS
    settings = getattr(full, "settings", None)
    map_id = getattr(settings, "map_id", None) if full.kind == "world" else None
    return MAPS[map_id][0] if map_id in MAPS else ""


class QuickWorld(Dialog):

    def __init__(self, parent, view, full):
        """``view``: New world's CreateWorldView; ``full``: the list or profile (mods_api.ModList)."""
        super().__init__(parent, TITLE, FROM_WORDS.get("settings" if full.kind == "world" and not full.mods
                                                        else full.kind, FROM_WORDS["mods"]).format(name=full.name)
                         + left_out_words(full), confirm=CREATE, header_icon="Worlds")
        self.needs_map = not list_map(full)
        if self.needs_map:   # room for three map pictures in a row
            self.MAX_WIDTH = WIDE
            self.setMinimumWidth(WIDE)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)   # the list's name may be another player's words
        self.view, self.full = view, full
        self.busy = False
        self.created = None           # the new world's id, once made
        self.body.addWidget(label("World name", "row-title"))
        self.name = QLineEdit()
        self.name.setMaxLength(NAME_LIMIT)
        self.name.setAccessibleName("World name")
        self.name.setText(clean_name(full.name)[:NAME_LIMIT])
        self.name.textChanged.connect(lambda _text: self.check())
        self.body.addWidget(self.name)
        self.tiles = {}
        self.paid_note = None
        if self.needs_map:
            from ..map_tiles import MapGrid, MapTile, map_names
            self.body.addWidget(hinted("Map", MAP_NOTE, "row-title"))
            for name in map_names():
                tile = MapTile(name)
                tile.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                tile.toggled.connect(lambda on, n=name: on and self.map_picked(n))
                self.tiles[name] = tile
            self.map_grid = MapGrid(self.tiles.values())
            self.body.addWidget(self.map_grid)
            self.paid_note = label(PAID_NOTE, "small", wrap=True)
            self.paid_note.hide()
            self.body.addWidget(self.paid_note)
            self.tiles["The Island"].setChecked(True)
        self.body.addWidget(label("Who can play", "row-title"))
        self.who_rows = {}            # ("solo" | "friends" | "crew", crew id) -> ChoiceRow
        choices = [(("solo", ""), SOLO_CHOICE, ""),
                   (("friends", ""), FRIENDS_CHOICE, FRIENDS_LATER)]
        for crew in crews_of(view.ctx)[:CREW_ROWS]:
            choices.append((("crew", crew.crew_id), f"Everyone in {crew.name}", ""))
        for key, title, words in choices:
            row = ChoiceRow(title, words)
            row.title.setTextFormat(Qt.TextFormat.PlainText)   # a crew's name is its makers' words
            row.setAutoExclusive(False)   # one of them is on, kept by pick_who (as Use in a world's choices)
            row.picked.connect(lambda key=key: self.pick_who(key))
            self.who_rows[key] = row
            self.body.addWidget(row)
        self.who_key = ("solo", "")
        self.pick_who(self.who_key)
        self.follow = None            # Follow updates: only when the world is linked to the list
        if links(view, full):
            # As New world's own switch: on for a list of mine, off (pinned) for someone else's. Said here,
            # so a world never follows a list without the sheet showing it.
            row = QWidget()
            across = QHBoxLayout(row)
            across.setContentsMargins(0, 4, 0, 0)
            across.setSpacing(10)
            across.addWidget(hinted(FOLLOW[full.kind], FOLLOW_LINE[full.kind], "row-title"), 1)
            self.follow = Toggle(FOLLOW[full.kind])
            self.follow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.follow.setChecked(getattr(full, "mine", True) is not False)
            across.addWidget(self.follow, 0, Qt.AlignmentFlag.AlignVCenter)
            self.body.addWidget(row)
        from .own_admin import AdminSwitch
        self.own_admin = AdminSwitch(view.ctx)   # as New world's own line: Create with it on gives the account
        self.body.addWidget(self.own_admin)
        self.kept_note = None         # a New world left half done isn't lost to this one
        draft = getattr(view, "draft", None)
        if draft is not None and draft.touched():
            self.kept_note = NoteLine("Info", DRAFT_KEPT)
            self.body.addWidget(self.kept_note)
        self.status = NoteLine("Alert", "")
        self.status.text.setTextFormat(Qt.TextFormat.PlainText)
        self.keep_in_sight(self.status)
        self.more = button(MORE_OPTIONS, self.more_options, "secondary", "Settings")
        self.more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.more.setAccessibleName("More options: the full New world steps, filled in")
        self.actions.insertWidget(0, self.more)
        for control in (self.cancel_button, self.confirm_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.check()

    # What is chosen -------------------------------------------------------------------------------------------
    def map_name(self):
        """The map picked here, or None when the profile brings its own."""
        return next((name for name, tile in self.tiles.items() if tile.isChecked()), None)

    def who(self):
        return self.who_key

    def follows(self):
        """Follow updates as switched here, or None when the world isn't linked to the list at all."""
        return self.follow.isChecked() if self.follow is not None else None

    def pick_who(self, key):
        self.who_key = key
        for name, row in self.who_rows.items():
            row.setChecked(name == key)

    def map_picked(self, name):
        if self.paid_note is not None:
            set_shown(self.paid_note, self.tiles[name].chip == "Paid expansion")
            if self.isVisible():
                self.fit()

    def problem(self):
        if appears_offline(self.view.ctx):
            return OFFLINE_TEXT
        return name_problem(self.name.text(), self.view.taken_names())

    def check(self):
        if self.busy:
            return
        problem = self.problem()
        typed = bool(self.name.text().strip())
        self.say(problem if typed or problem == OFFLINE_TEXT else "")
        self.confirm_button.setEnabled(not problem)

    def say(self, words):
        if self.status.text.text() != words:
            self.status.set("Alert", words, "warning")
            if self.isVisible():
                self.fit()

    # Actions --------------------------------------------------------------------------------------------------
    def accept(self):
        """Create: the world is made by New world's own view, which then opens it."""
        if self.busy or self.problem():
            return self.check()
        self.busy = True
        self.confirm_button.setEnabled(False)
        self.confirm_button.setText("Creating…")
        self.more.setEnabled(False)
        who, crew_id = self.who()
        try:
            started = self.view.quick_create(self.full, self.name.text(), self.map_name(), who, crew_id,
                                             self.made, self.failed, follow=self.follows(),
                                             game_admin=self.own_admin.toggle.isChecked())
        except Exception:   # noqa: BLE001 - the sheet never stays on "Creating…" with nothing on its way
            log.exception("The short New world sheet's create")
            self.failed(NOT_CREATED)
            return
        if not started and self.busy:   # nothing was sent and nothing said why: another create is on its way
            self.failed(ALREADY_CREATING)

    def made(self, world_id):
        self.created = world_id
        self.busy = False
        Dialog.accept(self)

    def failed(self, words):
        self.busy = False
        self.confirm_button.setText(CREATE)
        self.more.setEnabled(True)
        self.say(words or NOT_CREATED)
        self.confirm_button.setEnabled(not self.problem())

    def reject(self):
        if not self.busy:   # a create on its way finishes first: its answer closes or reopens the sheet
            super().reject()

    def more_options(self):
        """The full New world flow with the list in and this sheet's name, map and who plays filled in."""
        if self.busy:
            return
        who, crew_id = self.who()
        Dialog.reject(self)
        self.view.start_from_list(self.full, name=self.name.text(), map_name=self.map_name(), who=who,
                                  crew_id=crew_id, follow=self.follows(),
                                  game_admin=self.own_admin.toggle.isChecked())
