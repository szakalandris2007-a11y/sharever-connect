"""Host tools for a world that runs on a friend's PC (build13 feedback: a live host panel).

The world's owner and admins can save it now or message everyone in it from any PC: Connect asks
sharever.app, which passes it to the host PC (``worlds/request`` save, ``worlds/admin`` broadcast). Kicking
or banning someone needs the player list, which only the PC that runs the world reads: that is on the Live
tab there.
"""

import uuid

import shiboken6
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import button, card, label, line_edit
from ..social_qt import NOT_CONNECTED

NOTE = "The world runs on {host}. Connect passes these to it."
KICK_NOTE = "Kicking or banning someone is on the PC that runs the world."


def running_elsewhere(source, here):
    """True for a web world that runs on another PC and that this account may run: owner or admin."""
    if source is None or source[0] != "web" or here:
        return False
    world = source[1]
    return world.get("status") in ("running", "live") and world.get("role") in ("owner", "admin")


class RemoteHostTools(QWidget):
    def __init__(self, source, social, call, toast):
        super().__init__()
        self.social, self.call, self.toast = social, call, toast
        world = source[1]
        self.world_id = str(world.get("worldId") or "")
        frame, body = card(spacing=10, margins=(26, 20, 26, 20))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.addWidget(label("Host tools", "card-title"), 1)
        self.save = button("Save now", self.save_now, "secondary", "Save")
        top.addWidget(self.save)
        body.addLayout(top)
        host = world.get("hostName") or "a friend’s PC"
        body.addWidget(label(f"{NOTE.format(host=host)} {KICK_NOTE}", "small", wrap=True))
        say = QHBoxLayout()
        self.message = line_edit("Message everyone in the world")
        self.message.setMaxLength(200)
        self.message.returnPressed.connect(self.broadcast)
        say.addWidget(self.message, 1)
        self.send = button("Send", self.broadcast, "secondary")
        say.addWidget(self.send)
        body.addLayout(say)

    def save_now(self):
        if self.social is None or not hasattr(self.social, "request_world"):
            self.toast("Sign in to Sharever first", "Connect needs your account to save this world.", "error")
            return

        def done(_result, error):
            if not shiboken6.isValid(self):   # the world's page was rebuilt meanwhile
                return
            self.save.setEnabled(True)
            if error:
                self.toast("The world wasn’t saved", error, "error")
            else:
                self.toast("Saving the world", "The host PC saves it in a few seconds.", "success")

        self.save.setEnabled(False)
        if not self.social.request_world(self.world_id, "save", done):
            self.save.setEnabled(True)

    sending = False   # a message is on its way: Enter waited for nothing and sent it twice

    def broadcast(self):
        text = " ".join(self.message.text().split())
        if not text or self.sending:
            return

        def done(_reply, error, _code=None):
            self.sending = False
            if not shiboken6.isValid(self):
                return
            self.send.setEnabled(True)
            if error:
                self.toast("Message not sent", error, "error")
            else:
                self.message.clear()
                self.toast("Message sent", "Everyone in the world sees it.", "success")

        self.sending = True
        self.send.setEnabled(False)
        body = {"worldId": self.world_id, "action": "broadcast", "message": text[:200],
                "idempotencyKey": uuid.uuid4().hex}
        if not self.call("worlds/admin", body, done, "send that message"):
            self.sending = False
            self.send.setEnabled(True)
            self.toast("Message not sent", NOT_CONNECTED, "error")
