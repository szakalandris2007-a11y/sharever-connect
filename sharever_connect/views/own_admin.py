"""You are an admin in ARK in the worlds you create (0.5.3): New world's switch, the one line on a world's page
while your Steam account isn't known, and the press both share with the People tab (own_steam keeps the account)."""

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import Toggle, button, card, hinted, label, set_shown
from ..social_qt import NOT_CONNECTED

TITLE = "Make me an admin in ARK"
KEPT = "With the Steam account you use in your other worlds."
SIGNED_IN = "The Steam account signed in on this PC."
OTHER = ("With the Steam account you chose before. Another one is signed in now. You can change it on the world’s "
         "People tab.")
NO_STEAM = "Steam isn’t open, so this can’t be set yet. You can do it later on the world’s page."
NOT_YET = "You’re not an admin in ARK yet"
NOT_YET_WHY = "ARK needs your Steam account. Connect adds it once you have joined this world, or add it now."
MADE_ONE = "You’re an admin in ARK in this world"
MADE_WHY = ("ARK needs your Steam account. Connect adds it once you have joined this world, or add it now.")
ADD_MINE = "Add my Steam account"
STEAM_HERE = "Use this PC’s Steam account"
STEAM_OFF = ("Nobody is signed in to Steam on this PC. Open Steam with the account you play ARK with, then try "
             "again.")
FROM_NEXT = "It works from the next start."
FROM_NEXT_ALL = "It works from the next start, also in the other worlds you created."


def account_of(social):
    """Who is signed in to Sharever now, to notice a switch while an answer is on its way. None: not known."""
    look = getattr(social, "account", None)
    return look() if callable(look) else None


def known_steam(social):
    look = getattr(social, "known_steam", None)
    return look() if callable(look) else None


class AdminSwitch(QWidget):
    """New world's line: on by default, and creating the world with it on is the press that gives the account."""

    def __init__(self, ctx, changed=lambda on: None):
        super().__init__()
        self.ctx = ctx
        self.steam = None        # the account signed in to Steam now, while the page is open; never shown
        self.looks = 0
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 4, 0, 0)
        row.setSpacing(10)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title = hinted(TITLE, SIGNED_IN, "row-title")
        words.addWidget(self.title)
        self.line = label("", "small", wrap=True)
        words.addWidget(self.line)
        row.addLayout(words, 1)
        self.toggle = Toggle(TITLE)
        self.toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.toggle.setChecked(True)
        self.toggle.toggled.connect(changed)
        row.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        self.show_state()

    def social(self):
        return getattr(self.ctx, "social", None)

    def showEvent(self, event):
        super().showEvent(event)
        self.look()

    def look(self):
        read = getattr(getattr(self.ctx, "hosting", None), "own_steam_id", None)
        if not callable(read):
            return
        self.looks += 1
        at = self.looks

        def found(steam_id):
            if at == self.looks and shiboken6.isValid(self):
                self.steam = steam_id
                self.show_state()
        read(found)

    def possible(self):
        return bool(known_steam(self.social()) or self.steam)

    def show_state(self):
        kept = known_steam(self.social())
        if kept:
            words = OTHER if self.steam is not None and str(self.steam) != kept else KEPT
        else:
            words = SIGNED_IN if self.steam is not None else NO_STEAM
        plain = words in (KEPT, SIGNED_IN)   # which account it is: behind the "?"; what needs a look: in view
        if plain:
            self.title.set_tip(words)
        self.line.setText("" if plain else words)
        set_shown(self.line, not plain)
        self.toggle.setEnabled(self.possible())

    def created(self, world_id, on):
        """The world is made, here or in the short New world sheet. With the switch ``on`` its creator gets the right: by
        the account given before, else by the one signed in to Steam now. Off, nothing is sent for it by itself."""
        social = self.social()
        keep, leave = getattr(social, "keep_own_steam", None), getattr(social, "leave_out_steam", None)
        if not on:
            return leave(world_id) if callable(leave) else None
        if not callable(keep):
            return None
        if known_steam(social):
            return keep(None, first=world_id)
        read, account = getattr(getattr(self.ctx, "hosting", None), "own_steam_id", None), account_of(social)
        if callable(read):   # None: Steam isn't open. The world's page has the line and the button then
            read(lambda steam_id: steam_id is not None and keep(steam_id, first=world_id, account=account))


def give(world_id, role, call, social, ingame, toast, done):
    """The press on "Add my Steam account": sharever.app gets the account signed in to Steam now for this world,
    it is kept here, and the other worlds this account created get it too. ``done(steam id or None, given)``: None when
    nothing was sent or saved (said already)."""
    account = account_of(social)

    def known(steam_id):
        if account != account_of(social):   # someone else signed in to Sharever meanwhile: it isn't theirs
            return done(None, 0)
        if steam_id is None:
            toast("No Steam account found", STEAM_OFF, "error")
            return done(None, 0)

        def answered(_reply, error, _code=None):
            if error:
                toast("Your Steam account wasn’t saved", error, "error")
                return done(None, 0)
            confirm = getattr(ingame, "confirm_creator", None)
            if role == "owner" and callable(confirm):
                confirm(world_id, str(steam_id))
            keep = getattr(social, "keep_own_steam", None)

            def kept(others):
                toast("Your Steam account is saved", FROM_NEXT_ALL if others else FROM_NEXT, "success")
            if not callable(keep) or not keep(steam_id, kept, has=world_id, account=account):
                kept(0)
            done(steam_id, 1)

        if not call("worlds/steam-id", {"worldId": world_id, "steamId": str(steam_id)}, answered,
                    "save your Steam account"):
            toast("Your Steam account wasn’t saved", NOT_CONNECTED, "error")
            done(None, 0)

    if not ingame.own_steam_id(known):
        done(None, 0)


class NotAdminCard(QWidget):
    """The line on the page of a world where only your Steam account is missing for the right in ARK: one you created
    (asked here), or one whose creator made you an admin (SocialModel looks). With an account kept on this PC it is sent
    by itself and nothing has to be said."""

    def __init__(self, ctx, call, toast):
        super().__init__()
        self.ctx, self.call, self.toast = ctx, call, toast
        self.world_id, self.role = "", ""
        self.missing = {}        # (account, world id) -> True: nothing known there; asked once while Connect runs
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        frame, body = card(spacing=10, margins=(20, 14, 20, 14))
        across = QHBoxLayout()
        across.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title, self.why = label(NOT_YET, "row-title", wrap=True), label(NOT_YET_WHY, "small", wrap=True)
        words.addWidget(self.title)
        words.addWidget(self.why)
        across.addLayout(words, 1)
        self.press = button(ADD_MINE, self.pressed, "primary")
        self.press.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        across.addWidget(self.press, 0, Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(across)
        box.addWidget(frame)
        self.hide()
        self.source = None
        told = getattr(getattr(ctx, "social", None), "rights", None)
        if told is not None:
            told.connect(self.heard)

    def heard(self, world_id, *_):
        if self.source is not None and world_id == str(self.source[1].get("worldId") or ""):
            self.missing.clear()
            self.show_for(self.source)

    def show_for(self, source):
        """``source``: the page's (kind, world), or None. Asks sharever.app only for a world of yours, and only once."""
        social, self.source = getattr(self.ctx, "social", None), source
        world = source[1] if source is not None and source[0] == "web" else {}
        self.world_id, self.role = str(world.get("worldId") or ""), str(world.get("role") or "")
        mine = self.role == "owner"
        self.title.setText(NOT_YET if mine else MADE_ONE)
        self.why.setText(NOT_YET_WHY if mine else MADE_WHY)
        account, left = account_of(social), getattr(social, "steam_left_out", None)
        ingame = getattr(self.ctx, "hosting", None)
        if (not self.world_id or account is None or known_steam(social)
                or not callable(getattr(ingame, "own_steam_id", None))
                or mine and callable(left) and left(self.world_id) is True):   # made with the switch off
            return self.hide()
        if not mine:
            wants = getattr(social, "wants_steam", None)
            return self.setVisible(callable(wants) and wants(self.world_id) is True)
        key = (account, self.world_id)
        if key in self.missing:
            return self.setVisible(self.missing[key])
        self.hide()
        self.missing[key] = False   # asked: not again for each refresh of the page

        def answered(reply, error, code=None):
            if not shiboken6.isValid(self):
                return
            if error or not isinstance(reply, dict):
                if code not in ("not_there", "not_found"):   # those: a sharever.app without this list
                    self.missing.pop(key, None)   # not known: asked with the page's next look
                return
            you = next((p for p in reply.get("people") or () if p.get("you") is True), None)
            self.missing[key] = bool(you and you.get("owner") is True and you.get("steamIdSet") is not True)
            if self.world_id == key[1]:
                self.setVisible(self.missing[key] and not known_steam(social))

        if not self.call("worlds/in-game-admins", {"worldId": self.world_id}, answered,
                         "read who is an admin in ARK"):
            self.missing.pop(key, None)

    def pressed(self, _checked=False):
        self.press.setEnabled(False)
        world_id, social = self.world_id, getattr(self.ctx, "social", None)

        def done(steam_id, _given):
            if not shiboken6.isValid(self):
                return
            self.press.setEnabled(True)
            if steam_id is not None:
                for key in self.missing:
                    self.missing[key] = False
                self.hide()
        give(world_id, self.role, self.call, social, self.ctx.hosting, self.toast, done)
