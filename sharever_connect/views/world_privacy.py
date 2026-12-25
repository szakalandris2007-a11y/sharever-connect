"""Who can play in a world, after it was made (build22 had no way to change it).

The owner picks one of the three choices world creation offers: only them, friends they invite, or a crew. The
choice counts at once (0.5.6), except a crew when there are several: then one is picked first. One ``worlds/privacy`` call: {worldId, privacy: private | invite | crew, crewId only
for a crew}. Taking a world out of a crew asks first. sharever.app refuses the change while the world runs
(409): then the card says so and waits for a stop (``set_running`` frees it when the world stops or starts
again). Everyone but the owner never sees the card.
"""

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout

from ..components import IconTile, card, confirm, hinted, set_shown
from ..social import plain
from ..social_qt import NOT_CONNECTED
from ..theme import Select, TabStrip
from .mods_parts import NoteLine
from .parts import MARK

TITLE, TITLE_CREW = "Who can play", "Who can play and start it"
PRIVACY = {"solo": "private", "friends": "invite", "crew": "crew"}
CHOICES = {"solo": "Only me", "friends": "Invited friends", "crew": "My crew"}
WHY = ("Only me: nobody else sees it.\nInvited friends: the ones you pick can play. Only you can start it.\nMy crew: "
       "everyone in it can play, and start it on their own PC.")
NOW = {"solo": "Only you can play.", "friends": "You and the friends you invite can play."}
NARROW = 560
NARROW_WITH_CREW = 800   # the crew beside the three choices needs more
CREW_WIDTH = 220
PICK_CREW = "Pick a crew"
STOP_FIRST = "Stop the world to change who can play."
OWNER_ONLY = "Only the world’s owner can change who can play."
NO_CREWS = "You’re not in a crew yet. Make or join one in Friends."
GONE = "Sharever doesn’t know this world or that crew any more. Refresh and try again."
ERRORS = {"conflict": STOP_FIRST, "forbidden": OWNER_ONLY, "not_found": GONE}


def who_of(privacy, crew=""):
    """solo | friends | crew for a world's privacy as sharever.app names it (a crew's id or name means a crew world).
    A deleted crew's worlds stay "crew" there, without a crew: only their maker sees them."""
    if crew:
        return "crew"
    return "solo" if privacy in ("private", "crew") else "friends"


def privacy_body(world_id, who, crew_id=""):
    """The worlds/privacy body: the crew is named for a crew world and never otherwise."""
    body = {"worldId": world_id, "privacy": PRIVACY[who]}
    if who == "crew":
        body["crewId"] = crew_id
    return body


class _Fold(QObject):
    """The choice under its title in a narrow window."""

    def __init__(self, frame, line, crew_pick):
        super().__init__(frame)
        self.frame, self.line, self.crew_pick = frame, line, crew_pick
        frame.installEventFilter(self)

    def turn(self):
        least = NARROW if self.crew_pick.isHidden() else NARROW_WITH_CREW
        way = QBoxLayout.Direction.TopToBottom if self.frame.width() < least else QBoxLayout.Direction.LeftToRight
        if self.line.direction() != way:
            self.line.setDirection(way)
            self.line.removeWidget(self.crew_pick)   # under the choice it belongs to, or left of it
            self.line.insertWidget(2 if way == QBoxLayout.Direction.TopToBottom else 1, self.crew_pick, 0,
                                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

    def eventFilter(self, watched, event):   # noqa: N802
        if event.type() == QEvent.Type.Resize:
            self.turn()
        return False


class WhoCanPlay:
    """The card. ``crews()`` returns the account's crews (social.Crew); ``changed()`` runs after a change."""

    def __init__(self, source, call, toast, crews=lambda: (), changed=lambda: None):
        self.call, self.toast, self.crews, self.changed = call, toast, crews, changed
        world = source[1]
        self.world_id = str(world.get("worldId") or "")
        self.who = who_of(world.get("privacy"), world.get("crewId") or world.get("crewName"))
        self.crew_id = str(world.get("crewId") or "").lower()
        self.crew_name = plain(world.get("crewName"))
        self.saving = False
        self.locked = ""    # why nothing can change right now (the world runs), or ""
        self.running = None  # whether the world runs, as the world's page last said (None: not said yet)
        self.choosing = ""   # crew, while one of several is still to be picked
        self.frame, body = card(spacing=10, margins=(20, 12, 20, 12), kind="card")
        self.frame.setAccessibleName(TITLE)
        self.line = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.line.setSpacing(12)
        self.title = hinted(TITLE, WHY, "row-title")
        self.line.addWidget(self.title, 1, Qt.AlignmentFlag.AlignVCenter)
        self.crew_pick = Select()
        self.crew_pick.setSizeAdjustPolicy(Select.SizeAdjustPolicy.AdjustToContents)
        self.crew_pick.setMaximumWidth(CREW_WIDTH)   # a long crew name ends in "…": it made the page wider than the window
        self.crew_pick.setAccessibleName("Crew")
        self.crew_pick.setPlaceholderText(PICK_CREW)
        self.crew_pick.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.crew_pick.activated.connect(lambda _index: self.change("crew", self.picked_crew()))
        self.line.addWidget(self.crew_pick, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.strip = TabStrip()
        for key, words in CHOICES.items():
            self.strip.add(key, words, lambda k=key: self.pick(k)).setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.rows = self.strip.tabs
        self.line.addWidget(self.strip, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        across = QHBoxLayout()
        across.setSpacing(14)
        across.addWidget(IconTile("Lock", MARK), 0, Qt.AlignmentFlag.AlignVCenter)
        across.addLayout(self.line, 1)
        body.addLayout(across)
        self.note = NoteLine("Info", "")
        body.addWidget(self.note)
        self.fold = _Fold(self.frame, self.line, self.crew_pick)
        self.fill_crews()
        self.show_state()

    # Showing
    def fill_crews(self):
        crews = [(crew.crew_id.lower(), plain(crew.name)) for crew in self.crews() or ()
                 if getattr(crew, "crew_id", "")]
        if self.crew_id and all(crew_id != self.crew_id for crew_id, _name in crews):
            crews.insert(0, (self.crew_id, self.crew_name or "This world’s crew"))
        self.crew_pick.clear()
        for crew_id, name in crews:
            self.crew_pick.addItem(name, crew_id)   # an item's text is plain text, never markup
        self.crew_pick.setCurrentIndex(self.crew_pick.findData(self.crew_id) if self.crew_id else -1)

    def picked_crew(self):
        return str(self.crew_pick.currentData() or "")

    def pick(self, who):
        """A press on one of the three."""
        self.choosing = ""
        if who == "crew" and self.who != "crew":
            if self.crew_pick.count() > 1:   # which one? nothing changes until a crew is picked
                self.choosing = "crew"
                self.crew_pick.setCurrentIndex(-1)
            elif self.crew_pick.count() == 1:
                return self.change("crew", str(self.crew_pick.itemData(0)))
            else:
                self.show_state(NO_CREWS)
                return None
        elif who != self.who:
            return self.change(who, "")
        self.show_state()
        return None

    def now_words(self):
        if self.who == "crew":
            name = self.crew_name or next((plain(crew.name) for crew in self.crews() or ()
                                           if crew.crew_id.lower() == self.crew_id), "")
            return f"Everyone in {name or 'the crew'} can play and start it."
        return NOW[self.who]

    def show_state(self, note=""):
        """The strip on what the world is (or on My crew while one is picked), and why it can't change."""
        self.strip.select(self.choosing or self.who)
        self.title.setText(TITLE_CREW if (self.choosing or self.who) == "crew" else TITLE)
        several = self.crew_pick.count() > 1
        set_shown(self.crew_pick, self.choosing == "crew" or (self.who == "crew" and several))
        if self.locked:
            self.note.set("Alert", self.locked, "warning")
        elif note:
            self.note.set("Info", note)
        set_shown(self.note, bool(self.locked or note))
        free = not self.locked and not self.saving
        for tab in self.rows.values():
            tab.setEnabled(free)
        self.crew_pick.setEnabled(free)
        self.fold.turn()
        self.strip.follow()

    def set_running(self, running):
        """The world's page says whether the world runs. When that changes, a card that waited for a stop is
        free again (the stop came, or what the page knew was old: the next press asks sharever.app)."""
        running = bool(running)
        if running == self.running:
            return
        self.running = running
        if self.locked and shiboken6.isValid(self.frame):
            self.locked = ""
            self.show_state()

    # Changing
    def change(self, who, crew_id=""):
        """The world is for ``who`` from now on; the strip goes back when it can't be."""
        if self.saving or self.locked or (who == "crew" and not crew_id) or (who, crew_id) == (self.who, self.crew_id):
            return
        if self.who == "crew":
            name = self.crew_name or "its crew"
            if not confirm(self.frame.window(), f"Take this world out of {name}?",
                           "The crew can’t join or host it any more, unless you invite them. The world and its save "
                           "stay.", "Take it out"):
                self.crew_pick.setCurrentIndex(self.crew_pick.findData(self.crew_id))
                self.show_state()
                return
        self.saving = True
        self.show_state()

        def done(_reply, error, code=None):
            self.saving, self.choosing = False, ""
            if not shiboken6.isValid(self.frame):
                return
            if error:
                if code == "conflict":   # sharever.app changes nothing while the world runs
                    self.locked = STOP_FIRST
                self.crew_pick.setCurrentIndex(self.crew_pick.findData(self.crew_id) if self.crew_id else -1)
                self.toast("Who can play didn’t change", ERRORS.get(code, error), "error")
                self.show_state()
                return
            self.who, self.crew_id = who, crew_id
            at = self.crew_pick.findData(crew_id) if crew_id else -1
            self.crew_name = plain(self.crew_pick.itemText(at)) if at >= 0 else ""
            self.crew_pick.setCurrentIndex(at)
            self.show_state()
            self.toast("Who can play changed", self.now_words(), "success")
            self.changed()

        if not self.call("worlds/privacy", privacy_body(self.world_id, who, crew_id), done, "change who can play"):
            self.saving, self.choosing = False, ""
            self.show_state()
            self.toast("Who can play didn’t change", NOT_CONNECTED, "error")
