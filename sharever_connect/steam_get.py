"""The mods for the player's own ARK come through Steam (0.5.0).

ARK takes a mod only when the player's own Steam has it: a copy that another program puts into ARK's Mods folder
is downloaded again when the player joins (seen 23 December, first world with 16 mods). So Connect doesn't
download mods for the game. It says which ones Steam doesn't have yet, and opens their Workshop pages in the
Steam client one after another. The player presses Subscribe on each; nothing is subscribed without that press.

Steam's own record in the library (appworkshop_346110.acf) says what is subscribed. It is only ever read.
"""

import logging
import re

from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtGui import QDesktopServices

log = logging.getLogger(__name__)

STEAM_PAGE = "steam://url/CommunityFilePage/{id}"   # the item's Workshop page, in the Steam client
LOOK_MS = 2000                                      # how often Steam's record is read while pages are opened
SETTLE_MS = 20000                                   # after a run: how often ARK's Mods folder is looked at...
SETTLE_ROUNDS = 90                                  # ...while ARK still has to install mods (half an hour)
NO_STEAM = "Couldn’t open Steam. Open it yourself and try again."


class SteamGet(QObject):
    """One run at a time (``model.steam``): the pages of the mods Steam doesn't have yet, one after another.
    ``key`` is a world's id or a mod list's run key."""

    def __init__(self, model, read, open_page=None):
        super().__init__(model)
        self.model = model
        self.read = read                # () -> ids Steam is subscribed to, or None when unknown (worker thread)
        self.open_page = open_page or (lambda number: QDesktopServices.openUrl(QUrl(STEAM_PAGE.format(id=number))))
        self.have = frozenset()         # subscribed, as last read
        self.key = None
        self.numbers = ()
        self.index = 0
        self.problem = ""
        self.looking = False
        self.timer = QTimer(self)
        self.timer.setInterval(LOOK_MS)
        self.timer.timeout.connect(self.look)
        self.rounds = 0
        self.settling = QTimer(self)
        self.settling.setInterval(SETTLE_MS)
        self.settling.timeout.connect(self.settle)

    def start(self, key, numbers):
        """The player's own press. False when Steam already has all of ``numbers``."""
        numbers = tuple(number for number in numbers
                        if re.fullmatch(r"[0-9]{5,12}", str(number)) and number not in self.have)
        if not numbers or not key:
            return False
        self.key, self.numbers, self.index, self.problem = key, numbers, 0, ""
        log.info("Opening mods in Steam: %d to get (code M50)", len(numbers))
        self.timer.start()
        self._open()
        self.model.changed.emit()
        return self.key is not None

    def _open(self):
        if not self.open_page(self.numbers[self.index]):
            log.warning("Steam couldn't be opened for a mod (code M51)")
            self.stop(NO_STEAM)

    def follow(self):
        """Look at ARK's Mods folder now and then until everything is installed: Steam and ARK work outside
        Connect, and "ready" should show up by itself."""
        self.rounds = SETTLE_ROUNDS
        self.settling.start()

    def settle(self):
        self.rounds -= 1
        if self.rounds <= 0 or not self.model.waiting_for_ark():
            self.settling.stop()
            return
        self.model.check()

    def close(self):
        self.timer.stop()
        self.settling.stop()

    def stop(self, problem=""):
        self.timer.stop()
        self.key, self.numbers, self.index, self.problem = None, (), 0, problem
        self.model.changed.emit()

    def next(self):
        """Next mod: leave this one out for now."""
        if self.key is not None:
            self._advance(self.index + 1)

    def _advance(self, index):
        while index < len(self.numbers) and self.numbers[index] in self.have:
            index += 1
        if index >= len(self.numbers):
            self.stop()
            self.model.check()   # what is ready now
            self.follow()
            return
        self.index = index
        self._open()
        self.model.changed.emit()

    def look(self):
        if self.looking or self.key is None:
            return
        self.looking = True
        self.model._run(self.model.quick, self.read, self.looked)

    def looked(self, have):
        self.looking = False
        if have is None:
            return
        self.have = frozenset(have)
        if self.key is not None and self.numbers[self.index] in self.have:
            self._advance(self.index)

    def place(self, key):
        """(number of the mod on show from 1, how many, its title) while ``key``'s run is on, else None."""
        if key is None or key != self.key:
            return None
        return self.index + 1, len(self.numbers), self.model.title(self.numbers[self.index])


def page_words(place):
    """The one line of a run, on every screen."""
    number, count, title = place
    return f"{number} of {count}" + (f" · {title}" if title else "") + ". Press Subscribe on its page in Steam."
