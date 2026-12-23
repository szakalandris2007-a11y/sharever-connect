"""A world's People tab (build13 feedback): who can join the world, their roles, who plays now and who
played before (world_players), and inviting friends.

The member list comes from sharever.app (``worlds/members``). The owner makes someone an admin or a player
(``worlds/member-role``); the owner and admins remove a player (``worlds/member-remove``, after a question).
Inviting a friend sends ``worlds/invite``. Everyone else sees the list only.
"""

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import OneLine, Pill, button, card, confirm, divider, label
from ..social_qt import NOT_CONNECTED

ROLES = {"owner": "Owner", "admin": "Admin", "player": "Player"}
READ_ONLY = "Only the world’s owner and admins can invite or remove people."
NO_FRIENDS = "Friends you add in Friends show up here to invite."
ALL_IN = "All your friends are in this world already."
# build18 (the owner): a world on this PC only takes no invites (no call puts it in the account), so its People card
# offers what does: a new world in the account, which friends can be invited to.
LOCAL_ONLY = ("This world lives only on this PC, so nobody can be invited to it. To play with friends, make a "
              "world they can join with New world.")


def local_people(layout, new_world):
    """The People card of a world on this PC only: why nobody is invited, and New world (``new_world()``)."""
    frame, body = card(spacing=12, margins=(24, 20, 24, 20))
    body.addWidget(label(LOCAL_ONLY, "small", wrap=True))
    make = button("New world", lambda checked=False: new_world(), "secondary", "Plus")
    make.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    make.setAccessibleName("New world: make a world friends can join")
    body.addWidget(make, 0, Qt.AlignmentFlag.AlignLeft)
    frame.new_world = make
    layout.addWidget(frame)
    return frame


class WorldPeopleTab(QWidget):
    """``players``: a WorldPlayers (who plays now, who played before), shown to owners and admins."""

    def __init__(self, source, social, call, toast, players=None, changed=None):
        super().__init__()
        self.source, self.social, self.call, self.toast = source, social, call, toast
        self.changed = changed or (lambda: None)   # who can play changed: the world list is read again
        self.who = None                            # the owner's Who can play card (world_privacy), once read
        self.running = None                        # whether the world runs, as the world's page last said
        self.world_id = str(source[1].get("worldId") or "")
        self.role = str(source[1].get("role") or "")
        self.members = ()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        self.status = label("Loading who can join…", "small", wrap=True)
        column.addWidget(self.status)
        self.retry = button("Try again", self.load, "secondary")
        self.retry.hide()
        column.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)
        self.who_layout = QVBoxLayout()   # the owner's Who can play card goes here once the world is read
        self.who_layout.setContentsMargins(0, 0, 0, 0)
        column.addLayout(self.who_layout)
        self.list_frame, self.list_body = card(spacing=10, margins=(24, 20, 24, 20))
        self.list_frame.hide()
        column.addWidget(self.list_frame)
        self.players = players
        if players is not None:
            players.setVisible(self.manages)
            column.addWidget(players)
        self.invite_frame, self.invite_body = card(spacing=10, margins=(24, 20, 24, 20))
        self.invite_frame.hide()
        column.addWidget(self.invite_frame)
        self.load()

    @property
    def manages(self):
        return self.role in ("owner", "admin")

    # Reading
    def load(self):
        self.retry.hide()
        self.status.setText("Loading who can join…")
        self.status.show()
        if not self.world_id or self.social is None or not hasattr(self.social, "members"):
            return self.failed("Sign in to Sharever to see who can join.")
        if not self.social.members(self.world_id, self.loaded):   # nothing will answer: never stuck on Loading
            self.failed(NOT_CONNECTED)

    def failed(self, error):
        self.status.setText(error or "Connect couldn’t read who can join this world.")
        self.retry.setVisible(self.social is not None)

    def loaded(self, result, error):
        if not shiboken6.isValid(self):   # the world's page was rebuilt meanwhile
            return
        if error or result is None:
            return self.failed(error)
        order = {"owner": 0, "admin": 1}
        self.members = tuple(sorted(result.members, key=lambda p: (order.get(p.role, 2), p.label.lower())))
        self.status.setVisible(not self.manages)
        self.status.setText(READ_ONLY)
        self.show_who(result)
        self.show_members()
        self.show_invites()

    # Showing
    def show_who(self, result):
        """Who can play, for the owner: built once, from what sharever.app says the world is now. Nothing is
        shown when it didn't say."""
        if self.who is not None or self.role != "owner" or self.source[0] != "web":
            return
        world = self.source[1]
        privacy = world.get("privacy") or getattr(result, "privacy", "")
        crew_id = world.get("crewId") or getattr(result, "crew_id", "")
        if not privacy and not crew_id:
            return
        from .world_privacy import WhoCanPlay
        seen = {**world, "privacy": privacy, "crewId": crew_id,
                "crewName": world.get("crewName") or getattr(result, "crew_name", "")}

        def changed():
            self.changed()
            self.load()

        self.who = WhoCanPlay((self.source[0], seen), self.call, self.toast,
                              lambda: getattr(self.social, "crews", ()) or (), changed)
        if self.running is not None:
            self.who.set_running(self.running)
        self.who_layout.addWidget(self.who.frame)

    def set_running(self, running):
        """The world's page says whether the world runs: a Who can play card waiting for a stop follows."""
        self.running = bool(running)
        if self.who is not None:
            self.who.set_running(self.running)

    @staticmethod
    def clear(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout() is not None:
                WorldPeopleTab.clear(item.layout())

    def show_members(self):
        self.clear(self.list_body)
        count = len(self.members)
        self.list_body.addWidget(label(f"{count} {'person' if count == 1 else 'people'} can join", "card-title"))
        for person in self.members:
            self.list_body.addWidget(divider())
            self.list_body.addLayout(self.member_row(person))
        self.list_frame.show()

    def member_row(self, person):
        row = QHBoxLayout()
        row.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(OneLine(person.label, "row-title"))
        if person.tag:
            words.addWidget(OneLine(person.tag, "small"))
        row.addLayout(words, 1)
        row.addWidget(Pill(ROLES.get(person.role, "Player"), "success" if person.role == "owner" else "neutral"),
                      0, Qt.AlignmentFlag.AlignVCenter)
        if self.role == "owner" and person.role in ("admin", "player"):
            to = "player" if person.role == "admin" else "admin"
            change = button("Make player" if to == "player" else "Make admin",
                            lambda checked=False, p=person, r=to: self.set_role(p, r), "ghost")
            change.setAccessibleName(f"Make {person.label} {ROLES[to].lower()}")
            row.addWidget(change, 0, Qt.AlignmentFlag.AlignVCenter)
        if self.manages and (person.role == "player" or (self.role == "owner" and person.role == "admin")):
            remove = button("Remove", lambda checked=False, p=person: self.remove(p), "ghost")
            remove.setAccessibleName(f"Remove {person.label}")
            row.addWidget(remove, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def friends(self):
        feed = getattr(getattr(self.social, "friends", None), "friends", None) or ()
        inside = {person.user_id for person in self.members}
        return [person for person in feed if person.user_id not in inside]

    def show_invites(self):
        self.clear(self.invite_body)
        if not self.manages:
            self.invite_frame.hide()
            return
        self.invite_body.addWidget(label("Invite friends", "card-title"))
        everyone = getattr(getattr(self.social, "friends", None), "friends", None) or ()
        waiting = self.friends()
        if not waiting:
            self.invite_body.addWidget(label(ALL_IN if everyone else NO_FRIENDS, "small", wrap=True))
        for person in sorted(waiting, key=lambda p: p.label.lower()):
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addWidget(OneLine(person.label, "body"), 1)
            invite = button("Invite", lambda checked=False, p=person: self.invite(p), "secondary")
            invite.setAccessibleName(f"Invite {person.label}")
            row.addWidget(invite)
            self.invite_body.addLayout(row)
        self.invite_frame.show()

    # Changing
    pending = frozenset()   # people with a change on its way: a second click waits for the first

    def begin(self, person):
        if person.user_id in self.pending:
            return False
        self.pending = self.pending | {person.user_id}
        return True

    def finish(self, person):
        self.pending = self.pending - {person.user_id}
        return shiboken6.isValid(self)

    def send(self, person, sent, what):
        """After ``sent`` (the call's own True or False): a call that couldn't go says so at once."""
        if not sent:
            self.pending = self.pending - {person.user_id}
            self.toast(what, NOT_CONNECTED, "error")

    def set_role(self, person, role):
        if not self.begin(person):
            return

        def done(_reply, error, _code=None):
            if not self.finish(person):
                return
            if error:
                self.toast(f"{person.label}’s role didn’t change", error, "error")
            else:
                self.toast(f"{person.label} is {'an admin' if role == 'admin' else 'a player'} now", "", "success")
                self.load()

        self.send(person, self.call("worlds/member-role", {"worldId": self.world_id, "userId": person.user_id,
                                                          "role": role}, done, "change this person’s role"),
                  f"{person.label}’s role didn’t change")

    def remove(self, person):
        if not confirm(self.window(), f"Remove {person.label}?",
                       "They can’t join this world any more. You can invite them again later.", "Remove",
                       destructive=True):
            return
        if not self.begin(person):
            return

        def done(_reply, error, _code=None):
            if not self.finish(person):
                return
            if error:
                self.toast(f"{person.label} wasn’t removed", error, "error")
            else:
                self.toast(f"{person.label} was removed", "", "success")
                self.load()

        self.send(person, self.call("worlds/member-remove", {"worldId": self.world_id, "userId": person.user_id},
                                    done, "remove this person"), f"{person.label} wasn’t removed")

    def invite(self, person):
        if not self.begin(person):
            return

        def done(count, error):
            if not self.finish(person):
                return
            if error or not count:
                self.toast(f"{person.label} wasn’t invited", error or "Try again in a moment.", "error")
            else:
                self.toast(f"{person.label} was invited", "They can join this world now.", "success")
                self.load()

        self.send(person, self.social.invite(self.world_id, [person.user_id], done), f"{person.label} wasn’t invited")
