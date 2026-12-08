"""Managing friends and crews from Connect (contract 2.8, appParity): find players by handle, remove or
block a friend, unblock, make a crew, invite to it, remove members, leave or delete it.

Every action goes through SocialModel.call and is shown only while sharever.app takes 2.8 calls.
Names and handles are other players' display text: plain text only, never logged.
"""

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QMenu, QVBoxLayout

from ..components import Dialog, Pill, button, confirm, label, row


class FriendsManager:
    """The 2.8 actions of the Friends page. ``view`` is the FriendsView."""

    def __init__(self, view):
        self.view = view
        self.ctx = view.ctx

    @property
    def social(self):
        return self.view.social

    @property
    def available(self):
        social = self.social
        return bool(social is not None and getattr(social, "available", False) and getattr(social, "parity", False))

    def call(self, path, body, success, action, then=None):
        def done(reply, error, code):
            if error:
                self.ctx.toast(f"Couldn’t {action}", error, "error")
                return
            if success:
                self.ctx.toast(success, "", "success")
            if then is not None:
                then(reply)
            self.view.refresh_now()

        if not self.social.call(path, body, done, action):
            self.ctx.toast("Try again in a moment", "Connect is busy with sharever.app.", "info")

    # Friends ---------------------------------------------------------------------------------
    def friend_menu(self, person):
        """A More button for a friend's row: remove or block."""
        more = button("More", None, "ghost")
        more.setAccessibleName(f"More for {person.label}")
        menu = QMenu(more)
        menu.addAction("Remove friend…").triggered.connect(lambda checked=False: self.remove_friend(person))
        menu.addAction("Block…").triggered.connect(lambda checked=False: self.block(person))
        more.setMenu(menu)
        more.menu_ = menu
        return more

    def remove_friend(self, person):
        if confirm(self.view.window(), f"Remove {person.label}?",
                   "You stop being friends. Worlds they invited you to stay until they remove you.", "Remove",
                   destructive=True):
            self.call("social/friend-remove", {"userId": person.user_id}, f"{person.label} was removed",
                      "remove the friend")

    def block(self, person):
        if confirm(self.view.window(), f"Block {person.label}?",
                   "They can’t send you requests or invites, and you stop being friends. Unblock them any time.",
                   "Block", destructive=True):
            self.call("social/block", {"userId": person.user_id}, f"{person.label} was blocked", "block them")

    def show_blocked(self):
        def loaded(reply, error, code):
            if error:
                self.ctx.toast("Couldn’t read who you blocked", error, "error")
                return
            dialog = Dialog(self.view.window(), "Blocked players", "", confirm="Close", cancel=None)
            people = reply.get("blocked") or []
            for person in people:
                name = person.get("displayName") or (f"@{person['handle']}" if person.get("handle") else "Player")
                line = QHBoxLayout()
                line.addWidget(label(name, "body"), 1)
                unblock = button("Unblock", lambda checked=False, p=person, n=name: (
                    dialog.accept(), self.call("social/unblock", {"userId": p["userId"]}, f"{n} was unblocked",
                                               "unblock them")), "ghost")
                unblock.setAccessibleName(f"Unblock {name}")
                line.addWidget(unblock)
                dialog.body.addLayout(line)
            if not people:
                dialog.body.addWidget(label("Nobody is blocked.", "muted"))
            dialog.exec()

        self.social.call("social/blocked", {}, loaded, "read who you blocked")

    def search(self, query, show):
        """Find players by the start of their handle. ``show(players or None, error)``."""
        query = query.strip().lstrip("@")
        if len(query) < 2:
            show(None, "Type at least 2 letters of their handle.")
            return
        self.social.call("social/search", {"query": query[:40]},
                         lambda reply, error, code: show(None if error else reply.get("players") or [], error),
                         "find players")

    # Crews -----------------------------------------------------------------------------------
    def create_crew(self, name, done):
        name = " ".join(name.split())
        if not name:
            return
        self.call("crews/create", {"name": name[:40]}, f"Crew {name} made",
                  "make the crew", then=lambda reply: done())

    def crew_actions(self, crew):
        """Buttons for a crew's row, by the player's role in it."""
        owner = crew.role == "owner"
        more = button("Manage", None, "ghost")
        more.setAccessibleName(f"Manage {crew.name}")
        menu = QMenu(more)
        if crew.role in ("owner", "admin"):
            menu.addAction("Invite code…").triggered.connect(lambda checked=False: self.invite(crew))
        if owner:
            menu.addAction("Members…").triggered.connect(lambda checked=False: self.members(crew))
            menu.addSeparator()
            menu.addAction("Delete crew…").triggered.connect(lambda checked=False: self.delete_crew(crew))
        else:
            menu.addAction("Leave crew…").triggered.connect(lambda checked=False: self.leave_crew(crew))
        more.setMenu(menu)
        more.menu_ = menu
        return more

    def invite(self, crew, rotate=False):
        def got(reply, error, code):
            if error:
                self.ctx.toast("Couldn’t get the invite code", error, "error")
                return
            code_text = reply["inviteCode"]
            dialog = Dialog(self.view.window(), f"Invite to {crew.name}",
                            "Send this code. They paste it under Crews › Join crew, in Connect or on sharever.app.",
                            confirm="Copy code", cancel="Close")
            shown = label(code_text, "mono")
            shown.setAccessibleName("Invite code")
            dialog.body.addWidget(shown)
            fresh = button("New code", lambda: (dialog.reject(), self.invite(crew, rotate=True)), "ghost")
            fresh.setToolTip("The old code stops working")
            dialog.body.addLayout(row(fresh, None))
            if dialog.exec() == Dialog.DialogCode.Accepted:
                QGuiApplication.clipboard().setText(code_text)
                self.ctx.toast("Invite code copied", "Paste it into your crew’s chat.", "success")

        if rotate and not confirm(self.view.window(), "Make a new code?", "The old code stops working.", "New code"):
            return
        self.social.call("crews/invite-rotate" if rotate else "crews/invite", {"crewId": crew.crew_id}, got,
                         "get the invite code")

    def members(self, crew):
        dialog = Dialog(self.view.window(), f"Members of {crew.name}", "", confirm="Close", cancel=None)
        lines = QVBoxLayout()
        for person in crew.members:
            line = QHBoxLayout()
            line.addWidget(label(person.label, "body"), 1)
            if person.role == "owner":
                line.addWidget(Pill("Owner", "neutral"))
            else:
                kick = button("Remove", lambda checked=False, p=person: (dialog.accept(), self.kick(crew, p)), "ghost")
                kick.setAccessibleName(f"Remove {person.label} from {crew.name}")
                line.addWidget(kick)
            lines.addLayout(line)
        dialog.body.addLayout(lines)
        dialog.exec()

    def kick(self, crew, person):
        if confirm(self.view.window(), f"Remove {person.label} from {crew.name}?",
                   "They lose the crew’s worlds and its save copies.", "Remove", destructive=True):
            self.call("crews/kick", {"crewId": crew.crew_id, "userId": person.user_id},
                      f"{person.label} left {crew.name}", "remove them")

    def leave_crew(self, crew):
        if confirm(self.view.window(), f"Leave {crew.name}?", "You lose its worlds and the save copies on your PCs "
                   "stop updating. Join again with a new invite code.", "Leave", destructive=True):
            self.call("crews/leave", {"crewId": crew.crew_id}, f"You left {crew.name}", "leave the crew")

    def delete_crew(self, crew):
        if confirm(self.view.window(), f"Delete {crew.name}?", "Everyone leaves it. Its worlds stay with their "
                   "owners, shared with nobody.", "Delete crew", destructive=True):
            self.call("crews/delete", {"crewId": crew.crew_id}, f"{crew.name} was deleted", "delete the crew")


def search_rows(layout, players, add):
    """Fill ``layout`` with found players and an Add button for each one that isn't a friend yet."""
    for player in players:
        name = player.get("displayName") or "Player"
        handle = player.get("handle") or ""
        line = QHBoxLayout()
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(label(name, "body"))
        if handle:
            words.addWidget(label(f"@{handle}", "small"))
        line.addLayout(words, 1)
        if player.get("isFriend"):
            line.addWidget(Pill("Friends", "success"))
        elif player.get("pending") == "outgoing":
            line.addWidget(Pill("Request sent", "neutral"))
        elif player.get("pending") == "incoming":
            line.addWidget(Pill("Wants to be friends", "accent"))
        elif handle:
            action = button("Add", lambda checked=False, h=handle: add(h), "secondary", "Plus")
            action.setAccessibleName(f"Add {name}")
            line.addWidget(action)
        layout.addLayout(line)
