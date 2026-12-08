"""Friends: your Sharever friends, friend requests and crews, and the worlds they let you join.

Everything here comes from sharever.app through social_qt.SocialModel. Names and handles are
display text from other players: they are shown as plain text and never logged.
"""

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from ..components import Activity, Dialog, Dot, Pill, button, card, icon, label, line_edit, row
from ..pages import header, page
from ..social import handle_text
from ..social_qt import REFRESH_EVERY
from .common import HOME
from .friends_manage import FriendsManager, search_rows
from .network import CrewWorldsCard, join_friend

WEB_FRIENDS = "/app/friends"
ROLE = {"owner": "Owner", "admin": "Admin", "member": "Member"}
WORLDS_EMPTY = ("Friends’ worlds appear here once the host invites you or shares the world with your crew. "
                "Ask the host to invite you: on their PC, Worlds › More › Invite friends…")
HOW_TO_JOIN = ("To play in {name}’s world, they invite you from Connect (Worlds › More › Invite friends…) or "
               "on sharever.app, or share it with a crew you’re both in. It then shows up under Worlds you can "
               "join, with Join, whenever it’s running.")
PASSWORD_NOTE = "This world has a password. ARK asks for it when you join; ask {name} for it."


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
        elif item.layout() is not None:
            clear(item.layout())


def person_row(person, detail="", *actions, dot=None):
    """One line for a person: name, @handle and a detail, then the actions on the right."""
    line = QWidget()
    layout = QHBoxLayout(line)
    layout.setContentsMargins(18, 10, 18, 10)
    layout.setSpacing(12)
    if dot is not None:
        layout.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
    words = QVBoxLayout()
    words.setSpacing(2)
    words.addWidget(label(person.label, "row-title"))
    info = " · ".join(part for part in (person.tag, detail) if part)
    if info:
        words.addWidget(label(info, "small"))
    layout.addLayout(words, 1)
    for action in actions:
        layout.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)
    line.setAccessibleName(" ".join(part for part in (person.label, info) if part))
    return line


HOSTING_GUIDE = "/help/hosting"
# The same words as sharever.app, so friends and crews mean one thing everywhere.
ROLES_TITLE = "Friends: play together. Crew: play and host."
ROLES_TEXT = ("Every crew PC keeps a copy of the latest save, so anyone in the crew can start the world right "
              "where it stopped. One PC hosts at a time.")
ROLES = (("See the world", "Yes", "Yes"), ("Join and play", "Yes", "Yes"), ("Host", "No", "Yes"),
         ("Gets save copies", "No", "Yes"), ("Can opt out of hosting", "—", "Yes"))


def roles_card(ctx):
    """Friends or crew? A short card with the same table as the website."""
    box, layout = card(spacing=8, margins=(18, 14, 18, 14))
    layout.addWidget(label(ROLES_TITLE, "row-title"))
    layout.addWidget(label(ROLES_TEXT, "small", wrap=True))
    grid = QGridLayout()
    grid.setHorizontalSpacing(18)
    grid.setVerticalSpacing(4)
    for column, text in enumerate(("", "Friend", "Crew member")):
        if text:
            grid.addWidget(label(text, "row-title"), 0, column)
    for line, (what, friend, crew) in enumerate(ROLES, start=1):
        grid.addWidget(label(what, "small"), line, 0)
        for column, value in ((1, friend), (2, crew)):
            cell = label(value, "small")
            cell.setAccessibleName(f"{what}, {'friend' if column == 1 else 'crew member'}: "
                                   f"{'not applicable' if value == '—' else value}")
            grid.addWidget(cell, line, column)
    grid.setColumnStretch(3, 1)
    layout.addLayout(grid)
    more = button("Learn more", lambda: ctx.open_web(HOSTING_GUIDE), "ghost", "External")
    more.setToolTip("How hosting works on sharever.app")
    layout.addLayout(row(more, None))
    box.setAccessibleName("Friends or crew")
    return box


class FriendsView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.social = getattr(ctx, "social", None)
        self.manage = FriendsManager(self)
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        _, _, actions = header(layout, "Friends",
                               "Your Sharever friends and crews. Invite friends to your worlds from Worlds.")
        self.reload = button("Refresh", lambda: self.refresh_now(), "ghost", "Refresh")
        self.reload.setToolTip("Check sharever.app for new friends and requests")
        actions.addWidget(self.reload)
        web = button("Website", lambda: ctx.open_web(WEB_FRIENDS), "ghost", "External")
        web.setToolTip("Manage friends, your handle and crews on sharever.app")
        actions.addWidget(web)

        # Shown instead of everything else while the page can't load.
        self.gate, gate_layout = card(spacing=8, margins=(26, 24, 26, 24))
        mark = label("", "body")
        mark.setPixmap(icon("Users", "accent", 26).pixmap(26, 26))
        gate_layout.addWidget(mark)
        self.gate_title = label("", "section")
        self.gate_text = label("", "muted", wrap=True)
        gate_layout.addWidget(self.gate_title)
        gate_layout.addWidget(self.gate_text)
        self.gate_link = button("Link this PC", lambda: ctx.open_view(HOME), "primary", "Link")
        self.gate_web = button("Open sharever.app", lambda: ctx.open_web(WEB_FRIENDS), "secondary", "External")
        gate_layout.addLayout(row(self.gate_link, self.gate_web, None))
        layout.addWidget(self.gate)

        self.content = QWidget()
        body = QVBoxLayout(self.content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(16)
        layout.addWidget(self.content)

        self.activity = Activity("Loading friends")
        self.activity.hide()
        body.addWidget(self.activity)
        self.problem = label("", "error", wrap=True)
        self.problem.setAccessibleName("Friends problem")
        self.problem.hide()
        body.addWidget(self.problem)

        body.addWidget(roles_card(ctx))

        # Add a friend by handle.
        add_card, add_layout = card(spacing=8, margins=(18, 14, 18, 14))
        add_layout.addWidget(label("Add a friend", "row-title"))
        self.handle = line_edit("Their Sharever handle, like @alex")
        self.handle.setAccessibleName("Friend’s handle")
        self.handle.setMaxLength(41)
        self.handle.returnPressed.connect(self.add_friend)
        self.handle.textChanged.connect(self.update_buttons)
        self.send = button("Send request", lambda: self.add_friend(), "primary", "Plus")
        self.find = button("Find", self.find_players, "secondary", "Search")
        self.find.setToolTip("Find players by the start of their handle")
        add_layout.addLayout(row(self.handle, self.find, self.send, stretch_at=0))
        self.add_note = label("", "small", wrap=True)
        self.add_note.hide()
        add_layout.addWidget(self.add_note)
        self.found = QVBoxLayout()
        self.found.setSpacing(6)
        add_layout.addLayout(self.found)
        body.addWidget(add_card)

        # Friend requests, both ways.
        self.requests_card, requests_layout = card(spacing=0, margins=(0, 6, 0, 6))
        requests_layout.addLayout(self.group_title("Friend requests"))
        self.requests = QVBoxLayout()
        self.requests.setSpacing(0)
        requests_layout.addLayout(self.requests)
        self.requests_card.hide()
        body.addWidget(self.requests_card)

        # Friends.
        friends_card, friends_layout = card(spacing=0, margins=(0, 6, 0, 6))
        self.friends_title = self.group_title("Friends")
        friends_layout.addLayout(self.friends_title)
        self.friends_empty = label("No friends yet. Send a request with their Sharever handle, or share "
                                   "yours from sharever.app.", "muted", wrap=True)
        self.friends_empty.setContentsMargins(18, 4, 18, 12)
        friends_layout.addWidget(self.friends_empty)
        self.friends = QVBoxLayout()
        self.friends.setSpacing(0)
        friends_layout.addLayout(self.friends)
        self.blocked = button("Blocked players…", self.manage.show_blocked, "link")
        blocked_row = row(self.blocked, None)
        blocked_row.setContentsMargins(18, 4, 18, 4)
        friends_layout.addLayout(blocked_row)
        body.addWidget(friends_card)

        # Crews, and joining one by its invite code.
        crews_card, crews_layout = card(spacing=0, margins=(0, 6, 0, 10))
        crews_layout.addLayout(self.group_title("Crews"))
        self.crews_empty = label("You’re not in a crew yet. A crew shares worlds: everyone in it can join, "
                                 "and members can host.", "muted", wrap=True)
        self.crews_empty.setContentsMargins(18, 4, 18, 8)
        crews_layout.addWidget(self.crews_empty)
        self.crews = QVBoxLayout()
        self.crews.setSpacing(0)
        crews_layout.addLayout(self.crews)
        join = QVBoxLayout()
        join.setContentsMargins(18, 8, 18, 4)
        join.setSpacing(8)
        self.code = line_edit("Crew invite code")
        self.code.setAccessibleName("Crew invite code")
        self.code.setMaxLength(40)
        self.code.returnPressed.connect(self.join_crew)
        self.code.textChanged.connect(self.update_buttons)
        self.join = button("Join crew", self.join_crew, "secondary", "Plus")
        join.addLayout(row(self.code, self.join, stretch_at=0))
        self.join_note = label("", "small", wrap=True)
        self.join_note.hide()
        join.addWidget(self.join_note)
        self.crew_name = line_edit("New crew name")
        self.crew_name.setAccessibleName("New crew name")
        self.crew_name.setMaxLength(40)
        self.crew_name.returnPressed.connect(self.create_crew)
        self.make_crew = button("Make crew", self.create_crew, "secondary", "Plus")
        self.create_row = QWidget()
        create_layout = QHBoxLayout(self.create_row)
        create_layout.setContentsMargins(0, 0, 0, 0)
        create_layout.addWidget(self.crew_name, 1)
        create_layout.addWidget(self.make_crew)
        join.addWidget(self.create_row)
        crews_layout.addLayout(join)
        body.addWidget(crews_card)

        # Worlds friends and crews have shared with you, with Join.
        self.worlds = None
        if ctx.hosting is not None:
            self.worlds = CrewWorldsCard(ctx, "Worlds you can join")
            self.worlds.empty_text.setText(WORLDS_EMPTY)
            body.addWidget(self.worlds)
            ctx.hosting.changed.connect(self.worlds.refresh)
            ctx.hosting.changed.connect(self.update_joins)
        self.friend_joins = {}

        layout.addStretch()

        self.signature = None
        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_EVERY * 1000)
        self.timer.timeout.connect(self.tick)
        if self.social is not None:
            self.social.changed.connect(self.render)
        if ctx.device is not None:
            ctx.device.changed.connect(self.device_changed)
        self.render()

    def group_title(self, text):
        top = QHBoxLayout()
        top.setContentsMargins(18, 8, 14, 8)
        title = label(text, "group")
        top.addWidget(title)
        top.addStretch()
        top.title = title
        return top

    # Loading ---------------------------------------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        if self.social is not None:
            self.social.refresh()
            self.timer.start()
        self.render()
        if self.worlds is not None:
            self.worlds.refresh()

    def tick(self):
        if self.social is not None and not self.social.refresh():
            self.render()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def device_changed(self, *_):
        if self.social is not None and self.isVisible():
            self.social.refresh()
        self.render()

    def refresh_now(self):
        if self.social is not None:
            self.social.refresh(force=True)
        if self.worlds is not None:
            self.worlds.ask()

    # Drawing ---------------------------------------------------------------------------------------
    def render(self, *_):
        social = self.social
        reason = social.gate() if social is not None else "Friends aren’t available in this build."
        self.gate.setVisible(bool(reason))
        self.content.setVisible(not reason)
        self.reload.setVisible(not reason)
        if reason:
            linked = social is not None and social.linked
            self.gate_title.setText("Update sharever.app" if linked else "Friends need a linked PC")
            self.gate_text.setText(reason)
            self.gate_link.setVisible(social is not None and not linked)
            self.signature = None
            return
        self.activity.setVisible(social.loading and not social.loaded)
        self.problem.setText(social.error)
        self.problem.setVisible(bool(social.error))
        self.update_buttons()
        parity = self.manage.available
        self.find.setVisible(parity)
        self.blocked.setVisible(parity)
        self.create_row.setVisible(parity)
        signature = (social.friends, social.crews, social.presence, parity)
        if signature == self.signature:
            self.update_joins()
            return
        self.signature = signature
        self.draw_requests(social.friends)
        self.draw_friends(social.friends.friends)
        self.draw_crews(social.crews)
        self.update_joins()

    def draw_requests(self, friends):
        clear(self.requests)
        for person in friends.incoming:
            accept = button("Accept", lambda checked=False, p=person: self.respond(p, True), "primary", "Check")
            accept.setAccessibleName(f"Accept {person.label}")
            decline = button("Decline", lambda checked=False, p=person: self.respond(p, False), "ghost")
            decline.setAccessibleName(f"Decline {person.label}")
            self.requests.addWidget(person_row(person, "Wants to be friends", decline, accept))
        for person in friends.outgoing:
            self.requests.addWidget(person_row(person, "You sent a request", Pill("Waiting", "neutral")))
        self.requests_card.setVisible(bool(friends.incoming or friends.outgoing))

    def draw_friends(self, people):
        clear(self.friends)
        self.friend_joins = {}
        presence = self.social is not None and self.social.presence
        online = sum(1 for p in people if presence and p.presence and p.presence.online)
        title = f"Friends · {len(people)}" if people else "Friends"
        self.friends_title.title.setText(f"{title} · {online} online" if online else title)

        def order(person):
            seen = person.presence if presence and person.presence else None
            return (not (seen and seen.online), person.label.casefold())

        for person in sorted(people, key=order):
            seen = person.presence if presence else None
            if seen is None:
                how = button("How to join", lambda checked=False, p=person: self.how_to_join(p), "ghost")
                how.setAccessibleName(f"How to join {person.label}")
                extra = (self.manage.friend_menu(person),) if self.manage.available else ()
                self.friends.addWidget(person_row(person, "", how, *extra))
                continue
            detail = seen.text()
            if seen.password and seen.world_id:
                detail += " · Password"
            join = button("Join", lambda checked=False, p=person: self.join_world(p), "primary", "Play")
            join.setAccessibleName(f"Join {person.label}")
            join.setMinimumWidth(96)
            extra = (self.manage.friend_menu(person),) if self.manage.available else ()
            line = person_row(person, detail, join, *extra, dot=Dot("success" if seen.online else "neutral", 8))
            self.friend_joins[person.user_id] = (join, person)
            self.friends.addWidget(line)
        self.friends_empty.setVisible(not people)

    def joinable(self, person):
        """(crew world to join or None, why not). Join goes through the same path as Worlds you can join."""
        seen = person.presence
        if seen is None or not seen.online or not seen.world_id:
            return None, f"{person.label} isn’t hosting or playing in a world right now."
        if not seen.running:
            return None, f"{seen.world_name or 'Their world'} isn’t running yet."
        if not seen.can_join:
            return None, (f"{person.label} hasn’t invited you to {seen.world_name or 'this world'} yet. "
                          "Ask them to invite you.")
        model = getattr(self.ctx, "crew_worlds", None)
        world = next((w for w in (model.worlds() if model is not None else ()) if w.world_id == seen.world_id), None)
        if world is None or world.running is not True or world.target() is None:
            return None, "Connect is still finding the way in. Try again in a moment."
        if getattr(self.ctx.hosting, "joining", False):
            return None, "Finish joining the other world first."
        return world, ""

    def update_joins(self, *_):
        for join, person in self.friend_joins.values():
            try:
                world, why = self.joinable(person)
            except RuntimeError:   # a row being replaced
                continue
            join.setVisible(bool(person.presence and person.presence.world_id and person.presence.running))
            join.setEnabled(world is not None)
            tip = why or f"Join {world.name} through Sharever Network"
            if person.presence and person.presence.password:
                tip += "\n" + PASSWORD_NOTE.format(name=person.label)
            join.setToolTip(tip)

    def join_world(self, person):
        world, why = self.joinable(person)
        if world is None:
            self.ctx.toast("Can’t join yet", why, "info")
            return
        if person.presence.password:
            self.ctx.toast(f"{world.name} has a password", PASSWORD_NOTE.format(name=person.label), "info")
        join_friend(self.ctx, world)

    def how_to_join(self, person):
        Dialog(self.window(), f"Play with {person.label}", HOW_TO_JOIN.format(name=person.label),
               confirm="Got it", cancel=None).exec()

    def draw_crews(self, crews):
        clear(self.crews)
        for crew in crews:
            line = QWidget()
            layout = QVBoxLayout(line)
            layout.setContentsMargins(18, 10, 18, 10)
            layout.setSpacing(4)
            title = row(label(crew.name or "Crew", "row-title"), None,
                        Pill(ROLE.get(crew.role, crew.role.title() or "Member"), "neutral"),
                        *((self.manage.crew_actions(crew),) if self.manage.available else ()))
            layout.addLayout(title)
            names = ", ".join(member.label for member in crew.members[:8])
            if len(crew.members) > 8:
                names += f" and {len(crew.members) - 8} more"
            count = f"{len(crew.members)} member" + ("" if len(crew.members) == 1 else "s")
            layout.addWidget(label(f"{count}: {names}" if names else count, "small", wrap=True))
            worlds = ", ".join(name or "Unnamed world" for _, name in crew.worlds)
            layout.addWidget(label(f"Worlds: {worlds}" if worlds else "No worlds shared with this crew yet.",
                                   "small", wrap=True))
            line.setAccessibleName(f"Crew {crew.name}, {count}")
            self.crews.addWidget(line)
        self.crews_empty.setVisible(not crews)

    # Actions ---------------------------------------------------------------------------------------
    def update_buttons(self, *_):
        social = self.social
        ready = social is not None and social.available
        self.send.setEnabled(ready and handle_text(self.handle.text()) is not None)
        self.join.setEnabled(ready and bool(self.code.text().strip()))

    def note(self, widget, text, tone="small"):
        widget.setProperty("role", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.setText(text)
        widget.setVisible(bool(text))

    def find_players(self):
        def show(players, error):
            self.find.setEnabled(True)
            clear(self.found)
            if error:
                self.note(self.add_note, error, "error")
                return
            self.note(self.add_note, "" if players else "Nobody with a handle like that.")
            search_rows(self.found, players[:8], lambda handle: self.add_friend(handle))

        self.find.setEnabled(False)
        self.manage.search(self.handle.text(), show)

    def create_crew(self):
        if self.crew_name.text().strip():
            self.manage.create_crew(self.crew_name.text(), self.crew_name.clear)

    def add_friend(self, handle=None):
        handle = handle_text(self.handle.text() if handle is None else handle)
        if handle is None:
            self.note(self.add_note, "A handle is 1 to 40 letters, numbers, dots, dashes or underscores.", "error")
            return

        def done(_, error):
            self.send.setEnabled(True)
            if error:
                self.note(self.add_note, error, "error")
                return
            self.handle.clear()
            self.note(self.add_note, f"Request sent to @{handle}. They’ll see it in Connect and on sharever.app.")
            self.ctx.toast("Friend request sent", f"@{handle} can accept it on sharever.app or in Connect.", "success")

        if self.social is not None and self.social.add_friend(handle, done):
            self.send.setEnabled(False)
            self.note(self.add_note, "Sending…")

    def respond(self, person, accept):
        def done(_, error):
            if error:
                self.ctx.toast("Couldn’t answer the request", error, "error")
            elif accept:
                self.ctx.toast(f"You and {person.label} are friends", "You can invite them to your worlds now.",
                               "success")

        if self.social is not None:
            self.social.respond(person, accept, done)

    def join_crew(self):
        code = self.code.text().strip()

        def done(result, error):
            self.join.setEnabled(True)
            if error:
                self.note(self.join_note, error, "error")
                return
            self.code.clear()
            name = result[1] if result else "the crew"
            self.note(self.join_note, f"You joined {name}.")
            self.ctx.toast(f"You joined {name}", "Its worlds show up under Worlds you can join.", "success")

        if len(code) != 32 or any(ch not in "0123456789abcdefABCDEF" for ch in code):
            self.note(self.join_note, "An invite code is 32 letters and numbers. Copy it from the invite.", "error")
            return
        if self.social is not None and self.social.join_crew(code, done):
            self.join.setEnabled(False)
            self.note(self.join_note, "Joining…")
