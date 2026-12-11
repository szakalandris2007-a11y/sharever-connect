"""Send save to…: send this PC's newest save of a crew world to the crew PCs chosen, by hand.

Opens from Worlds → More on the PC that has the world's newest save. It joins the world's network first (a
few seconds), lists the crew PCs connected to it that may host the world, and sends the save to the ones
ticked, or to every one of them. The send itself is ReplicaSender.send_to: the package is checked before it
goes out, the receiving PC checks it again and never takes it over a newer save. Its steps, Cancel and
Try again are in Save copies.
"""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox

from ..components import Dialog, label
from ..words import pc_words

LOOKING = "Looking for your crew’s PCs…"
NOBODY_ONLINE = ("None of your crew’s PCs are connected right now. Send it to all of them anyway: each one gets it "
                 "once it connects while this PC is online, or when someone presses Start there.")


def choices(members):
    """The PCs to offer, from HandoverTransport.members: connected ones that may host, by name."""
    out = [m for m in members or () if m.get("connected") and m.get("mayHost") is not False and m.get("deviceId")]
    return sorted(out, key=lambda m: (m.get("name") or "").lower())


class SendSaveDialog(Dialog):
    def __init__(self, parent, ctx, world_id, name):
        super().__init__(parent, f"Send save · {name}", "The newest save of this world on this PC goes to the PCs "
                         "you choose. Each one checks it before keeping it, and never replaces a newer save.",
                         confirm="Send", cancel="Cancel")
        self.ctx, self.world_id, self.name = ctx, str(world_id).lower(), name
        self.status = label(LOOKING, "body", wrap=True)
        self.body.addWidget(self.status)
        self.everyone = QCheckBox("Every crew PC that may host it")
        self.everyone.setChecked(True)
        self.everyone.toggled.connect(self._changed)
        self.body.addWidget(self.everyone)
        self.boxes = []
        self.confirm_button.setEnabled(False)
        self.alive = True
        QTimer.singleShot(0, self.look)

    @property
    def crew(self):
        return getattr(self.ctx, "crew", None)

    def look(self):
        crew = self.crew
        sender = getattr(crew, "sender", None)
        transport = getattr(sender, "transport", None)
        spawn = getattr(crew, "spawn", None)
        if transport is None or spawn is None:
            self.status.setText("Sharever Network isn’t available on this PC, so the save can’t be sent from here.")
            return
        world_id = self.world_id

        def work():
            opened = getattr(transport, "open_world", None)
            if callable(opened) and opened(world_id) is False:
                return None
            ready = getattr(transport, "wait_ready", None)
            if callable(ready) and ready(world_id, timeout=30, cancelled=lambda: not self.alive) != "ready":
                return None
            members = getattr(transport, "members", None)
            return members(world_id) if callable(members) else []

        def done(members, error):
            closed = getattr(transport, "close_world", None)
            if callable(closed):
                try:
                    closed(world_id)   # stays joined a few minutes: the send reuses it
                except Exception:   # noqa: BLE001
                    pass
            if not self.alive:
                return
            if error is not None or members is None:
                self.status.setText("Couldn’t connect to Sharever Network in time. You can still send it to every "
                                    "crew PC that may host it: each one gets it once it connects.")
                self.confirm_button.setEnabled(True)
                return
            found = choices(members)
            if not found:
                self.status.setText(NOBODY_ONLINE)
            else:
                self.status.setText("Connected now:")
                for member in found:
                    box = QCheckBox(pc_words(member.get("name") or None, "A crew PC"))
                    box.device = member["deviceId"]
                    box.pc_name = member.get("name") or ""
                    box.setChecked(True)
                    box.setEnabled(False)
                    box.toggled.connect(self._changed)
                    self.body.insertWidget(self.body.count() - 1, box)
                    self.boxes.append(box)
            self.confirm_button.setEnabled(True)
            QTimer.singleShot(0, self.fit)

        spawn(work, done)

    def _changed(self, *_):
        for box in self.boxes:
            box.setEnabled(not self.everyone.isChecked())
        self.confirm_button.setEnabled(self.everyone.isChecked() or any(box.isChecked() for box in self.boxes))

    def chosen(self):
        """(device ids, names): empty ids for every crew PC that may host it."""
        if self.everyone.isChecked():
            return (), ()
        picked = [box for box in self.boxes if box.isChecked()]
        return tuple(box.device for box in picked), tuple(box.pc_name for box in picked)

    def accept(self):
        sender = getattr(self.crew, "sender", None)
        devices, names = self.chosen()
        problem = sender.send_to(self.world_id, devices, names) if sender is not None else "Nothing to send."
        if problem:
            self.ctx.toast(f"Couldn’t send the save of {self.name}", problem, "warning")
        else:
            self.ctx.toast(f"Sending the save of {self.name}", "Follow it in Save copies.", "info")
        super().accept()

    def done(self, result):
        self.alive = False
        super().done(result)
