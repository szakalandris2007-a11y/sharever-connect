"""Settings › My game (0.5.6): how ARK looks, sounds and behaves for the player on this PC, in any world.

One press on "Smooth play" takes the interruptions away; what is seen or heard is a picture that shows it
(my_game_pictures). A press is
saved into ARK's own file at once, off the UI thread (ark_own_game). ARK must be closed for it, so while it runs the
page says so and looks again by itself.
"""

import os
import stat

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import ark_own_game as own
from ..ark_client_settings import settings_path
from ..ark_join import ClientState, ark_client_state
from ..background import read_later
from ..components import SettingRow, button, card, label, set_shown
from ..simple_settings import Part, Row
from .my_game_pictures import PICTURES, PictureSwitch
from .parts import GAP, Tiles
from .settings_board import SwitchTile
from .settings_editor import set_toggle
from .settings_tiles import TileGrid

SAVE_AFTER_MS = 250      # a few quick presses are one save
LOOK_AGAIN_MS = 3000     # while ARK runs, or hasn't made its file yet
SHAKE = "CameraShakeScale"
NO_GAME = "no_game"
BACK, UNDO = "Back to my old settings", "Undo"

# Why the page can't be used, or a press wasn't kept: (picture, words, line)
REASONS = {
    NO_GAME: ("Search", "ARK isn’t on this PC", "Or Connect hasn’t found it yet."),
    own.Saved.ARK_OPEN: ("controller", "Close ARK first", "It would write its own settings over yours."),
    own.Saved.NO_FILE: ("Play", "Start ARK once", "It makes its settings file on the first start."),
    own.Saved.READ_ONLY: ("Lock", "ARK’s settings file is locked", "It is set to read-only on this PC."),
    own.Saved.UNREADABLE: ("Alert", "Connect can’t read ARK’s settings file", "So it leaves the file as it is."),
    own.Saved.FAILED: ("Alert", "That wasn’t saved", "ARK’s settings are as they were. Try again."),
}
WAITS = (own.Saved.ARK_OPEN, own.Saved.NO_FILE)   # it can pass by itself


def without(key, name, icon, why=""):
    """A tile that is on when ARK doesn't do it."""
    return Row(key, name, (Part(key, on=False, off=True),), why, switch=True, icon=icon)


def with_(key, name, icon, why=""):
    return Row(key, name, (Part(key),), why, switch=True, icon=icon)


CALM = (
    without("DisableDefaultCharacterItems", "Respawn without skins", "shirt",
            "When on, your bag isn’t filled with skins and costumes at each respawn."),
    without("bDisableMenuTransitions", "Menus without fades", "fade"),
    without("bNoTooltipDelay", "Item details at once", "pointer", "When on, they show as soon as you point at an item."),
    Row(SHAKE, "Camera without shake", (Part(SHAKE, on=0.0, off=own.BY_KEY[SHAKE].usual),), switch=True, icon="shake"),
    without("bCameraViewBob", "Walk without sway", "steps"),
    without("bDisableMeleeCameraSwingAnims", "Hit without swing", "fist"),
)
SMOOTH = Row("smooth", "Smooth play", tuple(part for row in CALM for part in row.parts),
             "One press for all six below.", switch=True, icon="Sparkle", whole=True)
GROUPS = (
    ("Smooth play", (SMOOTH, *CALM)),
    ("On screen", (
        with_("bPreventCrosshair", "Crosshair", "crosshair", "The world must allow it too."),
        with_("bPreventHitMarkers", "Hit markers", "target", "The world must allow them too."),
        with_("bFloatingNames", "Names over heads", "tag"),
        with_("bPreventColorizedItemNames", "Colored item names", "palette", "Each quality has its own color."),
        with_("bNoBloodEffects", "Blood", "drop"),
        with_("bDisableTorporEffect", "Blur when knocked out", "eyeoff"),
        with_("bMotionBlur", "Motion blur", "film"),
        with_("bFirstPersonRiding", "First-person riding", "horse"),
        with_("bJoinNotifications", "Join and leave messages", "door"),
        with_("bTemperatureF", "Temperature in °F", "thermometer"),
    )),
    ("Sound", (
        with_("DisableMenuMusic", "Menu music", "music"),
        with_("bPreventInventoryOpeningSounds", "Inventory sounds", "speaker"),
        with_("bPreventItemCraftingSounds", "Crafting sounds", "hammer"),
        with_("bToggleToTalk", "Press once to talk", "mic", "When off, you hold the talk key while you speak."),
    )),
)


LINES = {10: ((5, 5), (3, 3, 2, 2)), 4: ((4,), (2, 2))}   # how many pictures stand in each line: wide, narrow


class OwnTile(SwitchTile):
    """A tile for one of ARK's own options (or all of Smooth play's)."""

    def __init__(self, row):
        super().__init__(row, None)

    def show_values(self, values):
        self.value, _together = self.row.read(values)
        self.show_state()
        set_toggle(self.toggle, self.value)

    def take(self, on):
        self.moved.emit(self.row.write(on))


class MyGame(QWidget):
    """The page's content; Settings gives it its title and the way back."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.game = None        # the Installation last read
        self.values = None      # {key: value} as the page shows them
        self.waiting = {}       # pressed, not saved yet
        self.saving = False
        self.reason = None
        self.before = None      # everything as it was before Back to my old settings, for Undo
        self.old = {SHAKE: own.BY_KEY[SHAKE].usual}   # what a switched off calm tile goes back to
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(GAP)
        self.note, holder = card(spacing=0, margins=(0, 0, 0, 0))
        self.says = SettingRow("", " ")
        self.picture = self.says.lead("Info")
        self.act = self.says.add(button("", self.help_out, "secondary"))
        holder.addWidget(self.says)
        self.note.hide()
        layout.addWidget(self.note)
        self.tiles = []
        for title, rows in GROUPS:
            frame, inside = card(spacing=12, margins=(20, 18, 20, 20))
            made = [PictureSwitch(row) if row.id in PICTURES else OwnTile(row) for row in rows]
            if rows[0] is not SMOOTH:   # its first tile says it already
                inside.addWidget(label(title, "row-heading"))
            for tile in made:
                tile.moved.connect(self.take)
                tile.set_editable(False)
            self.tiles.extend(made)
            if rows[0] is SMOOTH:
                inside.addWidget(TileGrid(made, most=3, least=270))
            else:
                inside.addWidget(Tiles(made, *LINES[len(made)]))
            layout.addWidget(frame)
        foot = QHBoxLayout()
        self.back = button(BACK, self.go_back, "ghost", "Refresh")
        self.back.hide()
        foot.addWidget(self.back)
        foot.addStretch(1)
        layout.addLayout(foot)
        layout.addStretch(1)
        self.show_values({option.key: option.usual for option in own.OPTIONS})
        self.values = None
        self.saver = QTimer(self, singleShot=True, interval=SAVE_AFTER_MS)
        self.saver.timeout.connect(self.save)
        self.looker = QTimer(self, singleShot=True, interval=LOOK_AGAIN_MS)
        self.looker.timeout.connect(self.look)
        if ctx.preparation is not None:
            ctx.preparation.changed.connect(self.look)

    @property
    def folder(self):
        """Where the first original of ARK's file is kept."""
        return self.ctx.hosting.state_dir

    # Reading

    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        self.look()

    def hideEvent(self, event):   # noqa: N802
        super().hideEvent(event)
        self.looker.stop()
        self.save()

    def look(self, ahead=False):
        """Read ARK's file. ``ahead``: the page isn't open yet, but whatever stands over its tiles is known before it
        slides in, so nothing drops down afterwards (0.5.6)."""
        if not (ahead or self.isVisible()) or self.ctx.preparation is None:
            return
        inventory = self.ctx.preparation.inventory
        if inventory is None:   # still scanning: ``changed`` comes back here
            return
        game = next(iter(own.games(inventory.installations)), None)
        if game is None:
            return self.found((None, NO_GAME, False))   # nothing to read: said at once

        def read():
            found = own.read(game)
            if not isinstance(found, own.Saved) and ark_client_state() is not ClientState.CLOSED:
                return game, (own.Saved.ARK_OPEN, found), own.can_put_back(game, self.folder)
            return game, found, own.can_put_back(game, self.folder)
        read_later(self, "my-game", read, self.found)

    def found(self, answer):
        self.game, found, kept = answer
        if self.saving or self.waiting:
            return   # what was just pressed stands; its own answer follows
        reason, values = found if isinstance(found, tuple) else (None, found)
        if not isinstance(values, dict):
            reason, values = values, None
        self.values = values
        if values is not None:
            self.show_values(values)
        for tile in self.tiles:
            tile.set_editable(values is not None and reason is None)
        self.say(reason if reason is not None or self.reason in (None, NO_GAME, *WAITS) else self.reason)
        set_shown(self.back, kept and reason is None)
        if reason in WAITS and self.isVisible():
            self.looker.start()

    def show_values(self, values):
        for tile in self.tiles:
            tile.show_values(values)

    def say(self, reason):
        """The line above the tiles; None takes it away."""
        self.reason = reason
        if reason is not None:
            picture, title, line = REASONS[reason]
            self.picture.set_icon(picture)
            self.says.title.setText(title)
            self.says.set_detail(line)
            self.act.setText({NO_GAME: "Locate…", own.Saved.READ_ONLY: "Unlock it"}.get(reason, ""))
            set_shown(self.act, bool(self.act.text()))
        set_shown(self.note, reason is not None)

    def help_out(self):
        """The one button beside a reason Connect can do something about."""
        if self.reason == NO_GAME:
            self.ctx.preparation.choose_installation(self.window())
        elif self.reason is own.Saved.READ_ONLY and self.game is not None:
            path = settings_path(self.game)
            try:
                os.chmod(path, path.stat().st_mode | stat.S_IWRITE)
            except OSError:
                self.say(own.Saved.FAILED)
                return
            self.say(None)
            self.save()   # what was pressed and couldn't be kept

    # Saving

    def take(self, values):
        """A tile was pressed: shown at once, saved a moment later."""
        if self.values is None:
            return
        for key, value in values.items():
            calm = next(part.on for part in SMOOTH.parts if part.key == key) if key in own.SMOOTH else None
            if calm is not None and value == calm and self.values[key] != calm:
                self.old[key] = self.values[key]
            elif calm is not None and value != calm:
                value = self.old.get(key, value)
            self.values[key] = self.waiting[key] = value
        self.show_values(self.values)
        self.before = None
        self.back.setText(BACK)
        self.saver.start()

    def save(self):
        self.saver.stop()
        if self.saving or not self.waiting or self.game is None:
            return
        asked, self.waiting, self.saving = self.waiting, {}, True
        game, folder = self.game, self.folder
        read_later(self, "my-game-save", lambda: own.save(game, asked, folder),
                   lambda answer: self.saved(answer, asked), lambda _error: self.saved(own.Saved.FAILED, asked))

    def saved(self, answer, asked=None):
        self.saving = False
        if answer in (own.Saved.DONE, own.Saved.SAME):
            self.say(None)
            set_shown(self.back, True)
            self.save()   # pressed meanwhile
            return
        if answer is own.Saved.READ_ONLY and asked:
            self.waiting = {**asked, **self.waiting}   # kept for Unlock it; the tiles stay as pressed
            self.say(answer)
            return
        self.waiting = {}
        self.say(answer)
        self.look()   # the tiles as the file has them

    def go_back(self):
        """These options as they were before Connect first changed them, and Undo for that."""
        if self.saving or self.values is None:
            return
        game, folder = self.game, self.folder
        if self.before is not None:
            values, self.before = self.before, None
            self.back.setText(BACK)
            self.values = dict(values)
            self.show_values(self.values)
            self.waiting = dict(values)
            self.save()
            return
        before, self.saving = dict(self.values), True

        def done(answer):
            self.saved(answer)
            if answer in (own.Saved.DONE, own.Saved.SAME):
                self.before = before
                self.back.setText(UNDO)
                self.look()
        read_later(self, "my-game-save", lambda: own.put_back(game, folder), done,
                   lambda _error: self.saved(own.Saved.FAILED))
