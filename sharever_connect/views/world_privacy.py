"""Who can play in a world, after it was made (build22 had no way to change it).

The owner picks one of the three choices world creation offers: only them, friends they invite, or a crew
(picked from their crews). One ``worlds/privacy`` call: {worldId, privacy: private | invite | crew, crewId only
for a crew}. Taking a world out of a crew asks first. sharever.app refuses the change while the world runs
(409): then the card says so and waits for a stop (``set_running`` frees it when the world stops or starts
again). Everyone but the owner never sees the card.
"""

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout

from ..components import button, card, confirm, label, set_shown
from ..social import plain
from ..social_qt import NOT_CONNECTED
from .create_world import CREW_CHOICE, FRIENDS_CHOICE, SOLO_CHOICE
from .mods_parts import ChoiceRow, NoteLine

TITLE = "Who can play"
PRIVACY = {"solo": "private", "friends": "invite", "crew": "crew"}
DETAILS = {"solo": "Nobody else can see or join this world.",
           "friends": "Friends you invite can join. Invite them under Invite friends.",
           "crew": "Everyone in the crew can play, and any crew PC can host it."}
NOW = {"solo": "Now: only you.", "friends": "Now: you and the friends you invite."}
STOP_FIRST = "Stop the world to change who can play."
OWNER_ONLY = "Only the world’s owner can change who can play."
NO_CREWS = "You’re not in a crew yet. Make or join one in Friends."
GONE = "sharever.app doesn’t know this world or that crew any more. Refresh and try again."
ERRORS = {"conflict": STOP_FIRST, "forbidden": OWNER_ONLY, "not_found": GONE}


def sentence(words):
    """``words`` starting with a capital; nothing else changes (a crew's name keeps its own letters)."""
    return words[:1].upper() + words[1:]


def who_of(privacy, crew_id=""):
    """solo | friends | crew for a world's privacy as sharever.app names it (a crew id means a crew world)."""
    if privacy == "crew" or crew_id:
        return "crew"
    return "solo" if privacy == "private" else "friends"


def privacy_body(world_id, who, crew_id=""):
    """The worlds/privacy body: the crew is named for a crew world and never otherwise."""
    body = {"worldId": world_id, "privacy": PRIVACY[who]}
    if who == "crew":
        body["crewId"] = crew_id
    return body


class WhoCanPlay:
    """The card. ``crews()`` returns the account's crews (social.Crew); ``changed()`` runs after a change."""

    def __init__(self, source, call, toast, crews=lambda: (), changed=lambda: None):
        self.call, self.toast, self.crews, self.changed = call, toast, crews, changed
        world = source[1]
        self.world_id = str(world.get("worldId") or "")
        self.who = who_of(world.get("privacy"), world.get("crewId"))
        self.crew_id = str(world.get("crewId") or "").lower()
        self.crew_name = plain(world.get("crewName"))
        self.saving = False
        self.locked = ""    # why nothing can change right now (the world runs), or ""
        self.running = None  # whether the world runs, as the world's page last said (None: not said yet)
        self.frame, body = card(spacing=10, margins=(24, 20, 24, 20))
        self.frame.setAccessibleName(TITLE)
        body.addWidget(label(TITLE, "card-title"))
        self.now = label("", "small", wrap=True)
        body.addWidget(self.now)
        self.rows = {}
        for key, title in (("solo", SOLO_CHOICE[0]), ("friends", FRIENDS_CHOICE[0]), ("crew", CREW_CHOICE)):
            row = ChoiceRow(title, DETAILS[key])
            row.picked.connect(self.show_state)
            self.rows[key] = row
            body.addWidget(row)
        self.crew_pick = QComboBox()
        self.crew_pick.setAccessibleName("Crew")
        self.crew_pick.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.crew_pick.currentIndexChanged.connect(lambda _index: self.show_state())
        body.addWidget(self.crew_pick, 0, Qt.AlignmentFlag.AlignLeft)
        self.note = NoteLine("Info", "")
        body.addWidget(self.note)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.save = button("Change who can play", lambda checked=False: self.save_change(), "primary", "Users")
        self.save.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.save.setAccessibleName("Change who can play")
        buttons.addWidget(self.save)
        buttons.addStretch()
        body.addLayout(buttons)
        self.fill()

    # Showing
    def fill(self):
        """The choices as the world is now."""
        self.rows[self.who].setChecked(True)
        self.fill_crews()
        self.show_state()

    def fill_crews(self):
        crews = [(crew.crew_id.lower(), plain(crew.name)) for crew in self.crews() or ()
                 if getattr(crew, "crew_id", "")]
        if self.crew_id and all(crew_id != self.crew_id for crew_id, _name in crews):
            crews.insert(0, (self.crew_id, self.crew_name or "This world’s crew"))
        self.crew_pick.blockSignals(True)
        self.crew_pick.clear()
        for crew_id, name in crews:
            self.crew_pick.addItem(name, crew_id)   # an item's text is plain text, never markup
        at = self.crew_pick.findData(self.crew_id) if self.crew_id else 0
        self.crew_pick.setCurrentIndex(max(0, at))
        self.crew_pick.blockSignals(False)

    def picked(self):
        """(who, crew id) as chosen on the card."""
        who = next((key for key, row in self.rows.items() if row.isChecked()), self.who)
        return who, (str(self.crew_pick.currentData() or "") if who == "crew" else "")

    def now_words(self):
        if self.who == "crew":
            name = self.crew_name or next((plain(crew.name) for crew in self.crews() or ()
                                           if crew.crew_id.lower() == self.crew_id), "")
            return f"Now: everyone in {name}." if name else "Now: a crew."
        return NOW[self.who]

    def show_state(self):
        who, crew_id = self.picked()
        self.now.setText(self.now_words())
        set_shown(self.crew_pick, who == "crew" and self.crew_pick.count() > 0)
        different = (who, crew_id) != (self.who, self.crew_id if self.who == "crew" else "")
        no_crew = who == "crew" and not crew_id
        if self.locked:
            self.note.set("Alert", self.locked, "warning")
        elif no_crew:
            self.note.set("Info", NO_CREWS)
        set_shown(self.note, bool(self.locked) or no_crew)
        free = not self.locked and not self.saving
        for row in self.rows.values():
            row.setEnabled(free)
        self.crew_pick.setEnabled(free)
        self.save.setText("Changing…" if self.saving else "Change who can play")
        self.save.setEnabled(free and different and not no_crew)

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
    def save_change(self):
        who, crew_id = self.picked()
        if self.saving or self.locked or (who == "crew" and not crew_id):
            return
        if self.who == "crew" and (who != "crew" or crew_id != self.crew_id):
            name = self.crew_name or "its crew"
            if not confirm(self.frame.window(), f"Take this world out of {name}?",
                           "The crew’s members can’t join it any more unless you invite them, and the crew’s "
                           "PCs can’t host it. The world and its save stay.", "Take it out"):
                return
        self.saving = True
        self.show_state()

        def done(_reply, error, code=None):
            self.saving = False
            if not shiboken6.isValid(self.frame):
                return
            if error:
                if code == "conflict":   # sharever.app changes nothing while the world runs
                    self.locked = STOP_FIRST
                    self.rows[self.who].setChecked(True)
                self.toast("Who can play didn’t change", ERRORS.get(code, error), "error")
                self.show_state()
                return
            self.who, self.crew_id = who, crew_id
            self.crew_name = plain(self.crew_pick.currentText()) if who == "crew" else ""
            self.show_state()
            self.toast("Who can play changed", sentence(self.now_words().removeprefix("Now: ")), "success")
            self.changed()

        if not self.call("worlds/privacy", privacy_body(self.world_id, who, crew_id), done, "change who can play"):
            self.saving = False
            self.show_state()
            self.toast("Who can play didn’t change", NOT_CONNECTED, "error")
