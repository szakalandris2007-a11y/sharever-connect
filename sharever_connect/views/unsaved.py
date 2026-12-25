"""A world's changes that aren't saved yet, and saved ones its running server doesn't use yet (0.5.5, the owner:
"it should tell me that I have to save").

* ``SaveStrip``: a bar docked under the page while the world's Settings or Mods tab holds changes: how many, Discard
  and Save changes. The tab's own bar is the last row of a long page, so it was out of sight.
* ``Guard``: leaving the world's page, opening another world, starting the world and quitting ask first while there
  are changes. Closing the question changes nothing.
* ``OldSettings``: the worlds changed from this PC while they run. Their page says so until the world has stopped,
  or runs with that change.
"""

import logging

import shiboken6
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from ..components import Dialog, IconTile, button, card, label, set_shown
from .docked import DockedStrip

log = logging.getLogger(__name__)

TABS = (("settings", "Settings"), ("mods", "Mods"))   # the world page's tabs with a Save changes of their own
SAVE, DROP, STAY = "save", "drop", "stay"
MEANWHILE = "This world changed meanwhile. Your changes are still here: press Save changes again."

NOT_IN_USE = "Your saved changes aren’t in the running world yet. {when}"
WHEN_HERE = "They work after Save and stop, then Start."
WHEN_ELSEWHERE = "They work the next time it starts."


def unsaved_tabs(page):
    """[(name, tab)] of ``page``'s open tabs that hold changes, the tab on screen first."""
    found = []
    for key, name in TABS:
        tab = page.__dict__.get(f"{key}_tab")
        if tab is None or not shiboken6.isValid(tab) or getattr(tab, "given_up", False) or not hasattr(tab, "changed"):
            continue
        if tab.changed() or tab.saving:
            found.append((name, tab))
    return sorted(found, key=lambda item: item[0].lower() != page.tab)


def what_changed(tabs):
    """ "3 settings and its mods": what the changes in ``tabs`` are, for a sentence about the world."""
    parts = []
    for name, tab in tabs:
        if name == "Mods":
            parts.append("its mods")
        else:
            count = tab.change_count()
            parts.append(f"{count} setting{'' if count == 1 else 's'}" if count else "its settings")
    return " and ".join(sorted(parts, key=lambda part: part == "its mods"))


def may_quit(window, then):
    """False while Connect shouldn't close: a world's changes that aren't saved would go with it. The player keeps
    them, or ``then`` runs once they are saved."""
    strip = getattr(window, "save_strip", None)
    if strip is None or not unsaved_tabs(strip.page):
        return True
    window.restore_window()
    return strip.page.guard.may_go(then)


class SaveStrip(DockedStrip):
    """The docked bar of the world's page: how many changes, Discard and Save changes."""

    def __init__(self, stack, index, page, room=lambda height: None):
        super().__init__(stack, index, page, room)
        self.tab = None
        self.setObjectName("saveStrip")
        self.words = label("", "row-title", wrap=True)
        self.row.addWidget(self.words, 1)
        self.discard = button("Discard", self.press_discard, "secondary")
        self.save = button("Save changes", self.press_save, "primary")
        self.row.addWidget(self.discard)
        self.row.addWidget(self.save)
        page.unsaved.connect(self.follow)

    # What it shows ------------------------------------------------------------------------------
    def follow(self):
        """Shown while the world's page is open and one of its tabs holds changes; its words are that tab's own."""
        tabs = unsaved_tabs(self.page) if self.here() else []
        name, tab = tabs[0] if tabs else ("", None)
        self.tab = tab
        for key, _name in TABS:
            other = self.page.__dict__.get(f"{key}_tab")
            if other is not None and shiboken6.isValid(other):
                # this bar stands for its own one; with nothing to save there is none at all (0.5.6)
                set_shown(other.bar, other.changed() and other.can_edit and other is not tab)
        if tab is None:
            self.fold(False)
            return
        words = tab.changes.text()
        if not tab.saving and tab.stale():
            words = MEANWHILE
        elif name.lower() != self.page.tab:
            words = f"{name}: {words[:1].lower()}{words[1:]}"
        self.words.setText(words)
        self.save.setEnabled(tab.save.isEnabled())
        self.discard.setEnabled(tab.discard.isEnabled())
        self.fold(True)

    def press_save(self):
        if self.tab is not None and shiboken6.isValid(self.tab):
            self.tab.save_changes()

    def press_discard(self):
        if self.tab is not None and shiboken6.isValid(self.tab):
            self.tab.discard_changes()


class UnsavedDialog(Dialog):
    """Save changes, go on without them, or (Esc, ×) nothing at all: ``choice`` is SAVE, DROP or STAY."""

    def __init__(self, parent, title, detail, save, drop):
        super().__init__(parent, title, detail, confirm=save or "Keep editing", cancel=drop, header_icon="Save",
                         close_x=True)
        self.choice = STAY
        self.cancel_button.clicked.disconnect()
        self.cancel_button.clicked.connect(lambda _checked=False: self.choose(DROP))
        if save:
            self.confirm_button.clicked.disconnect()
            self.confirm_button.clicked.connect(lambda _checked=False: self.choose(SAVE))

    def choose(self, choice):
        self.choice = choice
        self.accept()


class Guard(QObject):
    """The questions of one world page. ``may_go`` and ``may_start`` answer True when nothing holds the player
    back; after Save they answer False and ``then`` runs once everything is saved."""

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.steps = None     # (tabs still to save, what comes after) while Save runs
        self.asking = False

    def ask(self, title, detail, save, drop):
        dialog = UnsavedDialog(self.page.window(), title, detail, save, drop)
        self.asking = True
        try:
            dialog.exec()
        finally:
            self.asking = False
        return dialog.choice

    def world_name(self):
        return str(self.page.title.text() or "This world")

    def may_go(self, then):
        """The page is about to show something else, or Connect to quit."""
        tabs = unsaved_tabs(self.page)
        if not tabs:
            return True
        if self.asking:
            return False
        if all(tab.saving for _name, tab in tabs):
            self.save_all(then)   # Save changes was just pressed: go on as soon as it is through
            return False
        choice = self.question("Save your changes?", "", "Save changes", "Don’t save", tabs)
        if choice == SAVE:
            self.save_all(then)
        elif choice == DROP:
            for _name, tab in tabs:
                tab.given_up = True
            self.page.unsaved.emit()
            # The tabs go after the page has: it fades out as it stood.
            QTimer.singleShot(0, self, lambda: [self.page.drop_tab(tab) for _name, tab in tabs])
            return True
        return False

    def may_start(self, then):
        """The world is about to start. Without saving, the changes wait in their tab."""
        tabs = unsaved_tabs(self.page)
        if not tabs:
            return True
        if self.asking:
            return False
        if all(tab.saving for _name, tab in tabs):
            self.save_all(then)
            return False
        choice = self.question("Save your changes first?", " Without saving, it starts without them.",
                               "Save and start", "Start without them", tabs)
        if choice == SAVE:
            self.save_all(then)
        return choice == DROP

    def question(self, title, more, save, drop, tabs):
        detail = f"{self.world_name()} has changes that aren’t saved yet: {what_changed(tabs)}.{more}"
        if any(not tab.save.isEnabled() and not tab.saving for _name, tab in tabs):
            # A value its row refuses: Save can't take it, so the first button goes back to it.
            return self.ask("Fix a marked setting first",
                            f"{self.world_name()} has a setting that can’t be saved the way it is.{more}", "", drop)
        return self.ask(title, detail, save, drop)

    # Save, then go on -------------------------------------------------------------------------------
    def save_all(self, then):
        self.steps = ([tab for _name, tab in unsaved_tabs(self.page)], then)
        self.next_step()

    def next_step(self):
        tabs, then = self.steps
        while tabs and not (shiboken6.isValid(tabs[0]) and tabs[0].changed()):
            tabs.pop(0)
        if not tabs:
            self.steps = None
            QTimer.singleShot(0, self, then)   # after the tab has finished with its own save
            return
        steps, tab = self.steps, tabs[0]
        if not tab.saving:   # already on its way otherwise
            tab.save_changes()
            if self.steps is steps and tabs and tabs[0] is tab and not tab.saving:
                self.steps = None   # it had to read the world first: nothing went out

    def tab_saved(self, tab):
        """A tab's changes are stored. The world's other tab has the new revision already, with what it changed
        (its world_updated)."""
        if self.steps is not None and self.steps[0] and self.steps[0][0] is tab:
            self.next_step()

    def tab_waiting(self, tab):
        """A tab shows its changes again: when that is the one being saved, the save didn't go through, and the
        player stays with it (its own message says why)."""
        if self.steps is not None and self.steps[0] and self.steps[0][0] is tab and not tab.saving and tab.changed():
            log.info("A world's changes couldn't be saved: staying on its page")
            self.steps = None


class OldSettings(QObject):
    """The worlds changed from this PC while they run, in this run of Connect: {world id: the change's revision}.
    A running server reads its settings only when it starts."""

    changed = Signal()

    PARTS = ("settings", "mods", "iniOverrides", "gameIniOverrides", "launch", "mapId")
    BLIND_S = 300.0   # the list of worlds wasn't read for this long: what ran elsewhere may have started again

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.waiting = {}
        self.heard = None        # the social model whose saves are followed
        self.listed = None       # ...and the list of worlds
        self.read_at = None      # when the list the last look was at was read
        self.listen()

    def listen(self):
        social = getattr(self.ctx, "social", None)
        told = getattr(social, "world_updated", None)
        if social is not None and social is not self.heard and hasattr(told, "connect"):
            told.connect(self.note)
            self.heard = social
        web = self.web()
        if web is not None and web is not self.listed and hasattr(getattr(web, "changed", None), "connect"):
            web.changed.connect(self.prune)
            self.listed = web

    def web(self):
        from .common import WORLDS
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        try:
            return getattr(views[WORLDS], "web", None) if views else None
        except (IndexError, KeyError, TypeError):
            return None

    # What runs ------------------------------------------------------------------------------------
    def scope(self, world):
        """The start scope of ``world`` when its server runs on this PC."""
        run = getattr(getattr(getattr(self.ctx, "hosting", None), "engine", None), "run", None)
        scope = getattr(run, "studio_scope", None)
        name = getattr(scope, "world_id", None)
        return scope if isinstance(name, str) and name.lower() == world else None

    def runs(self, world):
        if self.scope(world) is not None:
            return True
        web = self.web()
        row = web.by_id().get(world) if web is not None and hasattr(web, "by_id") else None
        if not isinstance(row, dict) or row.get("status") not in ("running", "live"):
            return False
        # This PC's own worlds: what runs here is known better here than in the site's list, which lags behind.
        return not row.get("hostIsThisDevice")

    # The changes ----------------------------------------------------------------------------------
    def note(self, body, reply):
        """A worlds/update that sharever.app took."""
        world = str((body or {}).get("worldId") or "").lower()
        if not world or not any(part in body for part in self.PARTS):
            return
        self.listen()
        revision = reply.get("revision") if isinstance(reply, dict) else None
        if self.runs(world):
            self.waiting[world] = revision if type(revision) is int else 0
            self.changed.emit()

    def waits(self, world):
        """True while ``world`` runs without a change saved here meanwhile."""
        world = str(world or "").lower()
        if world not in self.waiting:
            return False
        scope = self.scope(world)
        started = getattr(scope, "revision", None)
        if not self.runs(world) or (type(started) is int and 0 < self.waiting[world] <= started):
            del self.waiting[world]
            return False
        return True

    def prune(self):
        """The list of worlds came again: a world that has stopped takes its changes with its next start."""
        read, before = getattr(self.web(), "loaded_at", None), self.read_at
        self.read_at = read
        if not self.waiting:
            return
        blind = read is not None and before is not None and read - before > self.BLIND_S
        count = len(self.waiting)
        for world in list(self.waiting):
            if blind and self.scope(world) is None:
                del self.waiting[world]
            else:
                self.waits(world)
        if len(self.waiting) != count:
            self.changed.emit()

    def line(self, world):
        if not self.waits(world):
            return ""
        return NOT_IN_USE.format(when=WHEN_HERE if self.scope(str(world).lower()) is not None else WHEN_ELSEWHERE)


class NotInUse(QWidget):
    """The world page's line about it, over the tabs: a small card that stays as long as it is true."""

    def __init__(self):
        super().__init__()
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, layout = card(margins=(16, 12, 18, 12))
        row = QHBoxLayout()
        row.setSpacing(14)
        layout.addLayout(row)
        row.addWidget(IconTile("Info"))
        self.words = label("", "row-title", wrap=True)
        row.addWidget(self.words, 1)
        outer.addWidget(frame)
        self.hide()

    def say(self, text):
        if text:
            self.words.setText(text)
        self.setVisible(bool(text))
