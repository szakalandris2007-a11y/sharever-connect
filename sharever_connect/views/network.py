"""Sharever Network on screen: the firewall permission, your crew and the friend's world you're visiting.

Everything here reads ``evidence.network`` (a NetworkStatus filled in by HostingJobs) and never
blocks: the actions are HostingJobs.allow_network_firewall(), request_join_friend() and leave_friend().
A visit names its world and host (world_name, host_name) and this PC's link to the host
(self_path, self_ping_ms); when the network doesn't know them yet, the join and the members fill in.
Crew worlds come from HostingJobs.crew_worlds and handovers from evidence.handovers.
"""

import time

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..ark_join import JoinStage, show_ark
from ..components import plain_tip
from ..components import (OneLine, Activity, show_if, Collapsible, Dialog, Dot, Meter, Pill, button, card, confirm, divider, icon, label,
                          set_shown)
from ..local import Event
from .common import map_badge
from .state import (OFFLINE_JOIN, appearing_offline, RELAY_COPY_NOTE, TRANSFER_TITLES, TRANSFER_WORDS, map_name, replica_text, seconds_left_text,
                    transfer_detail, transfer_tip)

RELAY_TIP = ("Connected through the Sharever Relay, a backup route through Sharever’s servers. It works fine, with "
             "a slightly higher ping (delay).")
DIRECT_TIP = "A direct connection between your PCs."

FIREWALL_TITLE = "Sharever Network needs one-time Windows permission"
FIREWALL_BODY = "It only lets Sharever’s network program through the firewall. It doesn’t open your PC to the internet."
FIREWALL_DECLINED = ("Without it, friends can still connect, but only through the Sharever Relay, a backup route "
                     "with a slightly higher ping.")
FIREWALL_WAITING = "Waiting for you to answer the Windows prompt…"
FIREWALL_DONE = "Network permission set. Direct connections are on."
FIREWALL_UNASKED = "Windows didn’t ask this time. Try again in a moment."
FIREWALL_ROW = "Allow Sharever Network through Windows Firewall so your friends can connect directly."
FIREWALL_ROW_DECLINED = ("Windows Firewall permission is off, so your friends connect through the Sharever Relay, a "
                         "backup route with a slightly higher ping.")

EMPTY_CREW = "No one’s here yet. When friends join, they show up here."

MEMBER_STATES = {
    "connected": ("Connected", "success"),
    "searching": ("Finding a path…", "neutral"),
    "reconnecting": ("Reconnecting…", "warning"),
}

WARNINGS = {
    "relay": "Going through the Sharever Relay",
    "high_ping": "High ping",
    "very_high_ping": "Very high ping (delay)",
    "packet_loss": "Some data is getting lost",
    "unstable": "The connection is unstable",
}


# Words ---------------------------------------------------------------------------------------
def network_of(ctx):
    hosting = ctx.hosting
    return getattr(getattr(hosting, "evidence", None), "network", None) if hosting is not None else None


def ping_text(ms):
    return f"{ms} ms" if isinstance(ms, int) else ""


def loss_text(percent):
    return f"{percent}% loss" if isinstance(percent, int) and percent > 0 else ""


def warnings_text(member):
    words = [WARNINGS.get(code, "") for code in member.warnings]
    if "unstable" in member.warnings and member.ping_ms and member.jitter_ms:
        words[member.warnings.index("unstable")] += (f" (ping {member.ping_ms} ms, but it varied by up to "
                                                     f"{member.jitter_ms} ms over the last minute)")
    # The path badge already says "Relay"; repeat it only when it's not shown.
    if member.path == "relay":
        words = [word for code, word in zip(member.warnings, words) if code != "relay"]
    return " · ".join(word for word in words if word)


def visit_name(ctx, visit=None):
    """The friend's world name: from the network when it says, else from the join that started the visit."""
    hosting = ctx.hosting
    visit = visit or (network_of(ctx).guest if network_of(ctx) is not None else None)
    if visit is not None and visit.world_name:
        return visit.world_name
    target = getattr(hosting, "join_target", None)
    if (target is not None and getattr(target, "remote", False) and target.session
            and (visit is None or target.world == visit.world)):
        return target.session
    return "a friend’s world"


def host_of(visit):
    """The host's display name, when the network knows it."""
    if visit.host_name:
        return visit.host_name
    host = next((member for member in visit.members if member.is_host), None)
    return host.name if host is not None else ""


# sharever.app answers that settle by themselves while a join gets going: no red until this long.
# "forbidden" isn't one of them since 2.10: it means this player isn't allowed in, and says so at once.
SETTLING_CODES = ("not_running", "world_not_running", "not_announced")
JOIN_GRACE_S = 60
SETTLING_TEXT = "Getting connection details from sharever.app… usually under 30 seconds"
SETTLING_TIP = ("Connect asks sharever.app for the host PC’s address, then connects to it directly or through "
                "the Sharever Relay. This usually takes 10–30 seconds after the world shows as Running.")
STUCK_HINT = " If it stays like this, ask {host} to check the world is running in their Connect, then leave and join again."


def visit_state(visit, settling=False):
    """(word, tone) for the friend's world this PC visits."""
    if settling:
        return "Connecting…", "warning"
    if visit.problem:
        return "Needs attention", "error"
    if visit.game_traffic == "on" and visit.active_game_sessions > 0:
        return "Playing", "success"
    if visit.members_connected > 0:
        return "Connected", "success"
    if visit.game_traffic == "waiting_for_host":
        return "Waiting for the host", "warning"
    return "Connecting…", "warning"


def visit_link(visit):
    """(path, ping) to the friend's world.

    The network's link to the host when it knows it; otherwise "relay" if any live link uses the
    relay, and the highest ping.
    """
    path, ping = visit.self_path, visit.self_ping_ms
    if path in ("direct", "relay"):
        return path, ping if isinstance(ping, int) else None
    live = [member for member in visit.members if member.state == "connected"]
    paths = {member.path for member in live}
    path = "relay" if "relay" in paths else ("direct" if "direct" in paths else None)
    pings = [member.ping_ms for member in live if isinstance(member.ping_ms, int)]
    return path, (max(pings) if pings else None)


PORTS_TIP = ("Sharever Network gives your friend’s world its own ports (network numbers) on this PC, so it "
             "never clashes with a world you host yourself.")


def port_lines(visit, target=None):
    """"Game port 17777 → 7777" for each port netd mirrors on this PC for the friend's world."""
    names = {}
    if target is not None and getattr(target, "remote", False) and target.world == visit.world:
        names = {target.game_port: "Game port", target.query_port: "Query port"}
    return [f"{names.get(remote, 'Port')} {local} → {remote}" for local, remote in visit.local_ports]


def set_path(pill, path):
    if path == "direct":
        pill.set("Direct", "success")
        pill.setToolTip(DIRECT_TIP)
    elif path == "relay":
        pill.set("Relay", "neutral")
        pill.setToolTip(RELAY_TIP)
    show_if(pill, path in ("direct", "relay"))


def can_leave(hosting):
    return callable(getattr(hosting, "leave_friend", None))


def leave_world(ctx, parent):
    """Leave the friend's world. Asks first when this PC also hosts, so the right world stops."""
    hosting = ctx.hosting
    if not can_leave(hosting):
        return False
    network = network_of(ctx)
    name = visit_name(ctx)
    also_hosting = (network is not None and network.host is not None) or (ctx.view is not None and ctx.view.running)
    if also_hosting and not confirm(parent, f"Leave {name}?", "Your own world keeps running.", "Leave world"):
        return False
    hosting.leave_friend()
    return True


# Firewall ------------------------------------------------------------------------------------
class FirewallDialog(Dialog):
    """Explains the one Windows prompt, then follows the answer: asking, declined, ok."""

    def __init__(self, parent, allow):
        super().__init__(parent, FIREWALL_TITLE, FIREWALL_BODY, confirm="Allow", cancel="Not now")
        self.allow = allow
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.waiting = label(FIREWALL_WAITING, "row-title")
        self.body.addWidget(self.waiting)
        self.activity = Activity("Waiting for Windows")
        self.body.addWidget(self.activity)
        self.declined, declined_layout = card(kind="notice", spacing=8, margins=(14, 10, 14, 10))
        self.declined_text = label(FIREWALL_DECLINED, "body", wrap=True)
        declined_layout.addWidget(self.declined_text)
        self.retry = button("Retry", self.ask, "secondary")
        declined_layout.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)
        self.body.addWidget(self.declined)
        self.note = label("", "small", wrap=True)
        self.body.addWidget(self.note)
        self.state = None
        self.set_state("needs_permission")

    def accept(self):  # "Allow" asks Windows; the dialog stays open until the answer comes back
        self.ask()

    def ask(self):
        self.note.setText("")
        if self.allow():
            self.set_state("asking")
        else:
            self.note.setText(FIREWALL_UNASKED)
        show_if(self.note, bool(self.note.text()))

    def set_state(self, state):
        self.state = state
        asking = state == "asking"
        declined = state == "declined"
        show_if(self.waiting, asking)
        show_if(self.activity, asking)
        show_if(self.declined, declined)
        show_if(self.confirm_button, not declined)
        self.confirm_button.setEnabled(not asking)
        self.retry.setEnabled(not asking)
        if self.cancel_button is not None:
            self.cancel_button.setText("Close" if declined else "Not now")
        show_if(self.note, bool(self.note.text()))


class FirewallPrompt(QObject):
    """Shows the firewall explanation once per app session, and follows evidence.network.firewall."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.dialog = None
        self.shown = False        # shown by itself once this app session
        self.dismissed = False    # "Not now" was pressed: don't bring it up again by itself
        self.previous = None
        if ctx.hosting is not None:
            ctx.hosting.changed.connect(self.check)
        self.check()

    @property
    def state(self):
        network = network_of(self.ctx)
        return getattr(network, "firewall", "unknown") if network is not None else "unknown"

    @property
    def needed(self):
        return self.state in ("needs_permission", "declined")

    def check(self, *_):
        state = self.state
        previous, self.previous = self.previous, state
        if state == previous:
            return
        if state == "needs_permission" and not self.shown and not self.dismissed:
            self.open()
            return
        if state == "ok":
            if self.dialog is not None:
                self.close()
            if previous in ("needs_permission", "asking", "declined"):
                self.ctx.toast(FIREWALL_DONE, "", "success")
            return
        if self.dialog is not None and state in ("needs_permission", "asking", "declined"):
            self.dialog.set_state(state)

    def open(self):
        """Show the explanation (the Hosting page's Set up button calls this too)."""
        self.shown = True
        if self.dialog is None:
            self.dialog = FirewallDialog(self.ctx.window, self.allow)
            self.dialog.rejected.connect(self._not_now)
        state = self.state
        self.dialog.set_state(state if state in ("asking", "declined") else "needs_permission")
        self.dialog.open()
        self.dialog.raise_()
        return self.dialog

    def allow(self):
        hosting = self.ctx.hosting
        ask = getattr(hosting, "allow_network_firewall", None)
        return bool(ask()) if callable(ask) else False

    def _not_now(self):
        self.dismissed = True
        self.dialog = None

    def close(self):
        dialog, self.dialog = self.dialog, None
        if dialog is not None:
            dialog.rejected.disconnect(self._not_now)
            dialog.done(Dialog.DialogCode.Accepted)
            dialog.deleteLater()


class FirewallRow(QWidget):
    """A quiet notice with a Set up button, while the firewall permission is missing."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        frame, layout = card(kind="notice", spacing=0, margins=(16, 10, 12, 10))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        line = QHBoxLayout()
        line.setSpacing(12)
        self.text = label(FIREWALL_ROW, "body", wrap=True)
        line.addWidget(self.text, 1)
        self.setup = button("Set up", self.open, "secondary")
        self.setup.setToolTip("Explains the one Windows permission Sharever Network needs")
        line.addWidget(self.setup, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(line)

    def open(self):
        prompt = getattr(self.ctx, "firewall", None)
        if prompt is not None:
            prompt.open()

    def refresh(self):
        network = network_of(self.ctx)
        state = getattr(network, "firewall", "unknown") if network is not None else "unknown"
        self.text.setText(FIREWALL_ROW_DECLINED if state == "declined" else FIREWALL_ROW)
        set_shown(self, state in ("needs_permission", "declined"))


# Crew ----------------------------------------------------------------------------------------
class MemberRow(QWidget):
    """One crew member. Built once and then updated in place (0.4.8): pings change every few seconds, and a
    rebuilt row flickered."""

    def __init__(self, member):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(12)
        self.dot = Dot("neutral", 8)
        layout.addWidget(self.dot)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.name = label("", "row-title")
        self.state = label("", "small")
        title = QHBoxLayout()
        title.setSpacing(8)
        title.addWidget(self.name)
        self.host = Pill("Host", "neutral")
        self.host.setAccessibleName("Host")
        title.addWidget(self.host)
        title.addStretch()
        words.addLayout(title)
        words.addWidget(self.state)
        layout.addLayout(words, 1)
        self.warning = QLabel()
        self.warning.setPixmap(icon("Alert", "warning", 16).pixmap(16, 16))
        layout.addWidget(self.warning)
        self.loss = label("", "small")
        layout.addWidget(self.loss)
        self.ping = label("", "mono")
        self.ping.setAccessibleName("Ping")
        layout.addWidget(self.ping)
        self.path = Pill("", "neutral")
        layout.addWidget(self.path)
        self.member = None
        self.set_member(member)

    def set_member(self, member):
        if member == self.member:
            return
        self.member = member
        word, tone = MEMBER_STATES.get(member.state, MEMBER_STATES["searching"])
        self.dot.set_tone(tone)
        self.dot.setAccessibleName(word)
        self.name.setText(member.name)
        self.state.setText(word)
        self.host.setToolTip(plain_tip(f"{member.name} hosts this world"))
        show_if(self.host, member.is_host)
        detail = warnings_text(member)
        self.warning.setToolTip(detail)
        self.warning.setAccessibleName(f"Warning: {detail}" if detail else "")
        show_if(self.warning, bool(detail))
        self.loss.setText(loss_text(member.loss_percent))
        show_if(self.loss, bool(self.loss.text()))
        self.ping.setText(ping_text(member.ping_ms))
        show_if(self.ping, bool(self.ping.text()))
        set_path(self.path, member.path)
        self.setToolTip(detail)
        self.setAccessibleName(" · ".join(part for part in (
            member.name, "Host" if member.is_host else "", word,
            self.path.text.text() if member.path in ("direct", "relay") else "",
            self.ping.text(), self.loss.text(), detail) if part))


class CrewCard(QWidget):
    """"Your crew": who's connected to the world this PC hosts, and how."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        frame, layout = card(spacing=0, margins=(0, 8, 0, 8))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setContentsMargins(18, 8, 18, 8)
        top.addWidget(label("Your crew", "section"))
        top.addStretch()
        self.summary = label("", "small")
        top.addWidget(self.summary)
        layout.addLayout(top)
        self.problem_box, problem_layout = card(kind="notice", spacing=0, margins=(14, 10, 14, 10))
        self.problem = label("", "body", wrap=True)
        problem_layout.addWidget(self.problem)
        holder = QHBoxLayout()
        holder.setContentsMargins(18, 4, 18, 8)
        holder.addWidget(self.problem_box)
        layout.addLayout(holder)
        self.empty = label(EMPTY_CREW, "muted", wrap=True)
        self.empty.setContentsMargins(18, 4, 18, 10)
        layout.addWidget(self.empty)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        layout.addLayout(self.rows)
        self.members = []
        self.shown = None

    def refresh(self):
        network = network_of(self.ctx)
        world = network.host if network is not None else None
        set_shown(self, world is not None)
        if world is None:
            return
        connected = world.members_connected
        self.summary.setText(f"{connected} connected")
        problem = world.problem or network.problem
        self.problem.setText(problem)
        show_if(self.problem_box, bool(problem))
        show_if(self.empty, not world.members)
        if world.members == self.shown:
            return
        same_people = ([line.member.name for line in self.members] == [m.name for m in world.members]
                       and len(self.members) == len(world.members))
        self.shown = world.members
        if same_people:
            # Only pings, paths or states changed: update the rows where they are, nothing is rebuilt.
            for line, member in zip(self.members, world.members):
                line.set_member(member)
            return
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget():
                item.widget().hide()   # gone at once, not after the next paint
                item.widget().deleteLater()
        self.members = []
        for member in world.members:
            self.rows.addWidget(divider())
            line = MemberRow(member)
            self.members.append(line)
            self.rows.addWidget(line)


# Visiting ------------------------------------------------------------------------------------
class VisitCard(QWidget):
    """A compact card for the friend's world this PC is in. Used on Home and Hosting."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        frame, layout = card(spacing=8, margins=(18, 14, 18, 14))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.pill = Pill("Connecting…", "warning")
        top.addWidget(self.pill)
        top.addWidget(label("a friend’s PC", "caption"))
        top.addStretch()
        self.path = Pill("", "neutral")
        top.addWidget(self.path)
        self.ping = label("", "mono")
        self.ping.setAccessibleName("Ping")
        top.addWidget(self.ping)
        layout.addLayout(top)
        line = QHBoxLayout()
        line.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label("", "section", wrap=True)
        self.meta = label("", "small", wrap=True)
        words.addWidget(self.title)
        words.addWidget(self.meta)
        line.addLayout(words, 1)
        self.leave = button("Leave world", self.leave_or_cancel, "secondary")
        line.addWidget(self.leave, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(line)
        self.steps = label("", "", wrap=True)   # ARK was open at Join: how to find the world there
        self.steps.setTextFormat(Qt.TextFormat.PlainText)
        self.steps.setAccessibleName("How to join in ARK")
        layout.addWidget(self.steps)
        self.steps.hide()
        self.problem = label("", "error", wrap=True)
        layout.addWidget(self.problem)
        ports = QWidget()
        ports_layout = QVBoxLayout(ports)
        ports_layout.setSpacing(4)
        ports_layout.addWidget(label("Ports on this PC", "caption"))
        self.ports = label("", "mono", wrap=True)
        self.ports.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.ports.setAccessibleName("Ports on this PC")
        self.ports.setToolTip(PORTS_TIP)
        ports_layout.addWidget(self.ports)
        self.technical = Collapsible("Technical details", ports)
        self.technical.setObjectName("")  # sits inside this card, not a card of its own
        layout.addWidget(self.technical)
        self.since = {}        # world id -> when this PC started visiting it (monotonic seconds)
        self.reported = {}     # world id -> the backend code last written to Diagnostics
        self.grace = QTimer(self)
        self.grace.setSingleShot(True)
        self.grace.timeout.connect(self.refresh)

    def settling(self, visit):
        """True while sharever.app's "not yet" is a normal short wait, not a problem worth red text."""
        started = self.since.setdefault(visit.world, time.monotonic())
        left = JOIN_GRACE_S - (time.monotonic() - started)
        if visit.backend_error in SETTLING_CODES and visit.members_connected == 0 and left > 0:
            self.grace.start(int(left * 1000) + 50)
            return True
        return False

    def report(self, visit):
        """One Diagnostics line each time sharever.app's answer for the visited world changes."""
        code = visit.backend_error or "ok"
        if self.reported.get(visit.world, "ok") != code:
            self.reported[visit.world] = code
            diagnostics = getattr(self.ctx, "diagnostics", None)
            if diagnostics is not None:
                diagnostics.record(Event.NETWORK_BACKEND, code=code, role="guest")

    def leave_or_cancel(self):
        network = network_of(self.ctx)
        if self.joining() is not None and (network is None or network.guest is None):
            self.ctx.hosting.cancel_join()
        else:
            leave_world(self.ctx, self.window())
        self.refresh()

    def joining(self):
        """The remote join this PC is making, before the friend's world shows up on the network."""
        hosting = self.ctx.hosting
        target = getattr(hosting, "join_target", None)
        if getattr(hosting, "joining", False) and target is not None and getattr(target, "remote", False):
            return target
        return None

    def open_steps(self, visit):
        """What to do in an ARK that was already open at Join, "" once the player is in the world."""
        hosting = self.ctx.hosting
        target, stage = getattr(hosting, "join_target", None), getattr(hosting, "join_stage", None)
        if (stage not in (JoinStage.OPEN_CONNECTING, JoinStage.IN_OPEN_ARK) or target is None
                or target.world != visit.world):
            return ""
        return stage.text(target)

    def refresh(self):
        network = network_of(self.ctx)
        visit = network.guest if network is not None else None
        pending = self.joining() if visit is None else None
        set_shown(self, visit is not None or pending is not None)
        if pending is not None:
            self.title.setText(f"Joining {pending.session}")
            self.pill.set("Joining…", "warning")
            stage = self.ctx.hosting.join_stage
            self.meta.setText(stage.text(pending) if stage is not None else "Connecting to your friend’s PC…")
            show_if(self.path, False)
            show_if(self.ping, False)
            show_if(self.problem, False)
            show_if(self.steps, False)
            self.leave.setText("Cancel")
            self.leave.setEnabled(True)
            self.leave.setToolTip("Stop joining this world")
            show_if(self.technical, False)
            return
        if visit is None:
            return
        self.leave.setText("Leave world")
        name = visit_name(self.ctx, visit)
        self.title.setText(f"Visiting {name}")
        self.report(visit)
        settling = self.settling(visit)
        word, tone = visit_state(visit, settling)
        steps = self.open_steps(visit)
        self.steps.setText(steps)
        show_if(self.steps, bool(steps))
        if steps and word == "Playing":
            word = "Connected"   # a Refresh of ARK's list looks like a player here
        self.pill.set(word, tone)
        host = host_of(visit)
        count = visit.members_connected
        crew = (SETTLING_TEXT if settling else
                f"{count} {'player' if count == 1 else 'players'} connected" if count else "Nobody connected yet")
        self.meta.setText(f"Hosted by {host} · {crew}" if host else crew)
        self.meta.setToolTip(SETTLING_TIP if settling else "")
        path, ping = visit_link(visit)
        set_path(self.path, path)
        self.ping.setText(ping_text(ping))
        show_if(self.ping, bool(self.ping.text()))
        problem = "" if settling else visit.problem
        if problem and visit.backend_error in SETTLING_CODES:
            problem += STUCK_HINT.format(host=host or "the host")
        self.problem.setText(problem)
        show_if(self.problem, bool(problem))
        leavable = can_leave(self.ctx.hosting)
        self.leave.setEnabled(leavable)
        self.leave.setToolTip("Leave this world. Your own world keeps running." if leavable else "Coming soon")
        lines = port_lines(visit, getattr(self.ctx.hosting, "join_target", None))
        self.ports.setText("\n".join(lines))
        show_if(self.technical, bool(lines))


# Crew worlds ---------------------------------------------------------------------------------
CREW_EMPTY = "Nothing shared with you yet. When a friend invites you, their world shows up here."
NOT_RUNNING = "Not running right now"
CREW_ERROR = "Couldn’t refresh your crew’s worlds."


def crew_error_text(error):
    """The quiet note under the list. The engine's own words already say what failed when they start so."""
    if not error:
        return ""
    if error.startswith(("Couldn’t", "Couldn't", "Link ", "Sharever couldn’t", "Sharever didn’t let", "Sharever is busy")):
        return error
    return f"{CREW_ERROR} {error}"


def visits_elsewhere(ctx, world_id):
    """True while ARK is open and this PC visits another friend's world: Join would cut that game off."""
    hosting = getattr(ctx, "hosting", None)
    visiting = getattr(getattr(hosting, "network", None), "guest_world", None)
    return (getattr(hosting, "ark_client_open", False) is True and isinstance(visiting, str)
            and visiting.lower() != str(world_id).lower())


# Join with ARK already open (0.5.2) --------------------------------------------------------------
class OpenArkDialog(Dialog):
    """The one thing Connect can't do in an open ARK is pick the world, so this says how. It opens as Join is
    pressed, turns to the steps when the world answers here, and closes by itself when the join ends. The rest of
    Connect stays usable beside it, and closing it leaves the visit as it is."""

    DIMS = False

    def __init__(self, ctx, target, parent):
        super().__init__(parent, f"Joining {target.session}", JoinStage.OPEN_CONNECTING.message,
                         confirm="Go to ARK", cancel="Close")
        self.setModal(False)
        self.ctx, self.join = ctx, target
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.confirm_button.clicked.disconnect()
        self.confirm_button.clicked.connect(self.go)
        self.confirm_button.setEnabled(False)
        self.stage = JoinStage.OPEN_CONNECTING
        ctx.hosting.changed.connect(self.follow)
        self.follow()

    def follow(self):
        hosting = self.ctx.hosting
        stage, target = hosting.join_stage, hosting.join_target
        if target is None or target.world != self.join.world or stage in (
                JoinStage.CONNECTED, JoinStage.CANCELLED, JoinStage.IN_GAME, None):
            self.stage = stage
            if self.isVisible():
                self.reject()
            return
        if stage is self.stage:
            return
        self.stage = stage
        ready = stage is JoinStage.IN_OPEN_ARK
        if ready:
            self.heading.setText(f"{self.join.session} is ready in ARK")
        elif stage not in (JoinStage.CHECKING, JoinStage.OPEN_CONNECTING):
            self.heading.setText(f"Couldn’t join {self.join.session}")
        self.detail.setText(stage.text(self.join))
        self.confirm_button.setEnabled(ready)
        self.fit()

    def go(self):
        if show_ark():
            self.accept()
        else:
            self.detail.setText(f"{self.stage.text(self.join)} Switch to ARK yourself, for example with Alt+Tab.")
            self.fit()

    def done(self, result):
        try:
            self.ctx.hosting.changed.disconnect(self.follow)
        except (RuntimeError, TypeError):
            pass   # it already let go
        super().done(result)


def guide_open_ark(ctx, target):
    """Show the steps for an ARK that is already open. Nothing waits for them."""
    for earlier in ctx.window.findChildren(OpenArkDialog):   # Join pressed again
        earlier.reject()
    dialog = OpenArkDialog(ctx, target, ctx.window)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    dialog.show()
    return dialog


def join_friend(ctx, world):
    """Join a friend's world through Sharever Network; the visit card takes over from here."""
    from .state import appearing_offline
    hosting = ctx.hosting
    target = world.target()
    join = getattr(hosting, "request_join_friend", None)
    if appearing_offline(ctx):
        return False
    network = getattr(hosting, "network", None)
    here = str(getattr(network, "guest_world", None) or "").lower() == str(world.world_id).lower()
    if target is None or not callable(join) or (getattr(hosting, "joining", False) and not here):
        return False
    from .mods import check_before_join
    if not check_before_join(ctx, world.world_id, world.name, ctx.window):
        return False
    from ..map_access import MISSING, check_map
    state, words = check_map(world.map, world.name)
    if state == MISSING:
        from ..components import Dialog
        box = Dialog(ctx.window, "This PC’s ARK doesn’t have this map", words, confirm="Join anyway",
                     cancel="Close")
        if box.exec() != Dialog.DialogCode.Accepted:
            return False
    started = bool(join(target))
    if started and hasattr(hosting, "changed"):
        hosting.changed.emit()
        if getattr(hosting, "ark_client_open", False) is True:
            guide_open_ark(ctx, target)
    return started


class CrewWorldsCard(QWidget):
    """Your crew's worlds: who hosts what, whether it's up, and a Join button. Used on Home and Worlds."""

    def __init__(self, ctx, title="Your crew’s worlds"):
        super().__init__()
        self.ctx = ctx
        frame, layout = card(spacing=0, margins=(0, 6, 0, 6))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setContentsMargins(18, 8, 14, 8)
        top.addWidget(label(title, "group"))
        top.addStretch()
        layout.addLayout(top)
        self.empty = QWidget()
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setContentsMargins(18, 4, 18, 12)
        empty_layout.setSpacing(6)
        self.empty_text = label(CREW_EMPTY, "muted", wrap=True)
        empty_layout.addWidget(self.empty_text)
        layout.addWidget(self.empty)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        layout.addLayout(self.rows)
        self.error = label("", "small", wrap=True)
        self.error.setContentsMargins(18, 6, 18, 8)
        self.error.setAccessibleName("Crew worlds note")
        layout.addWidget(self.error)
        self.joins = {}
        self.mods = {}
        self.shown = None
        model = getattr(ctx, "client_mods", None)
        if model is not None:
            model.changed.connect(self.refresh_mods)

    def refresh_mods(self):
        for line in self.mods.values():
            line.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.ask()

    def ask(self):
        """Ask for a fresh list. HostingJobs throttles it, so the normal poll can call this freely."""
        model = getattr(self.ctx, "crew_worlds", None)
        if model is not None:
            model.refresh()

    def refresh(self):
        model = getattr(self.ctx, "crew_worlds", None)
        if self.isVisible():
            self.ask()
        worlds = model.worlds() if model is not None else []
        hosting = self.ctx.hosting
        joining = bool(getattr(hosting, "joining", False))
        note = crew_error_text(model.error()) if model is not None else ""
        self.error.setText(note)
        show_if(self.error, bool(note))
        show_if(self.empty, not worlds)
        show_if(self.empty_text, not note)
        if tuple(worlds) != self.shown:
            self.shown = tuple(worlds)
            # Rows are kept by world id while their world is the same (redesign phase 2): a friend's world
            # starting rebuilds its own row, not every row.
            kept = getattr(self, "kept", {})
            fresh, joins, mods = {}, {}, {}
            for world in worlds:
                entry = kept.get(world.world_id)
                if entry is None or entry[0] != world:
                    self.joins, self.mods = {}, {}
                    line = self.row(world)
                    entry = (world, line, self.joins.get(world.world_id), self.mods.get(world.world_id))
                fresh[world.world_id] = entry
                joins[world.world_id] = entry[2]
                if entry[3] is not None:
                    mods[world.world_id] = entry[3]
            keep = {id(entry[1]) for entry in fresh.values()}
            while self.rows.count():
                widget = self.rows.takeAt(0).widget()
                if widget is not None and id(widget) not in keep:
                    widget.hide()   # gone at once, not after the next paint
                    widget.deleteLater()
            for entry in fresh.values():
                self.rows.addWidget(divider())
                self.rows.addWidget(entry[1])
                entry[1].show()
            self.kept, self.joins, self.mods = fresh, joins, mods
        for world in worlds:
            self.update_join(self.joins[world.world_id], world, joining, self.ctx)
        mods = getattr(self.ctx, "client_mods", None)
        if mods is not None:
            mods.track([(world.world_id, world.name) for world in worlds])
        self.refresh_mods()

    @staticmethod
    def update_join(join, world, joining, ctx=None):
        """Join is on only for a world that is running (exactly True) and reachable (ports known)."""
        host = world.host_name or "Your friend"
        if world.running is not True:
            join.setEnabled(False)
            join.setToolTip(plain_tip(f"{host} isn’t hosting right now."))
        elif world.target() is None:
            join.setEnabled(False)
            join.setToolTip("Connect can’t reach this world yet. Try again in a few seconds.")
        elif ctx is not None and appearing_offline(ctx):
            join.setEnabled(False)
            join.setToolTip(OFFLINE_JOIN)
        elif ctx is not None and visits_elsewhere(ctx, world.world_id):
            from .web_worlds import OTHER_VISIT
            join.setEnabled(False)
            join.setToolTip(OTHER_VISIT)
        else:
            join.setEnabled(not joining)
            join.setToolTip("Finish joining the other world first" if joining else
                            plain_tip(f"Join {world.name} through Sharever Network"))

    def row(self, world):
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(14)
        layout.addWidget(map_badge(world.map, 38))
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(OneLine(world.name, "row-title"))
        running = world.running is True
        if not running:
            words.addWidget(label(NOT_RUNNING, "small"))
        detail = [f"hosted by {world.host_name}" if world.host_name else "", map_name(world.map) if world.map else ""]
        words.addWidget(label(" · ".join(part for part in detail if part), "small"))
        from .mods import ModsLine
        mods = ModsLine(self.ctx, world.world_id, world.name)
        words.addWidget(mods)
        self.mods[world.world_id] = mods
        layout.addLayout(words, 1)
        state = QHBoxLayout()
        state.setSpacing(6)
        dot = Dot("success" if running else "neutral", 7)
        state.addWidget(dot)
        state.addWidget(label("Online" if running else "Offline", "small"))
        layout.addLayout(state)
        join = button("Join", lambda checked=False, w=world: join_friend(self.ctx, w), "primary", "Play")
        join.setMinimumWidth(96)
        join.setAccessibleName(f"Join {world.name}")
        self.update_join(join, world, bool(getattr(self.ctx.hosting, "joining", False)), self.ctx)  # never enabled by default
        layout.addWidget(join)
        self.joins[world.world_id] = join
        line.setAccessibleName(f"{world.name}, {'online' if running else 'offline'}")
        return line


# Handoff -------------------------------------------------------------------------------------
HANDOFF_SLOGAN = "The host left. The adventure didn’t."
HANDOFF_READY = "Ready. This PC can host it now"
HANDOFF_DELIVERED = "Your world is with its new host"
HANDOFF_SUPERSEDED = "Someone else took over this world. Nothing was lost."
HANDOFF_RETRYING = "Retrying…"
SAFE_PILL = "Safe to turn off your PC"


def handoff_words(handoff):
    """(title, detail, tone) for a Handoff."""
    world = handoff.world or "this world"
    if handoff.stage == "handing_off":
        return "Changing host…", handoff.step or f"Getting {world} ready for its next host.", "warning"
    if handoff.stage == "progress":
        parts = [f"{round(100 * (handoff.done or 0))}%", handoff.step, seconds_left_text(handoff.seconds_left)]
        title = f"Receiving {world}" if handoff.role == "target" else f"Sending {world} to its new host"
        return title, " · ".join(part for part in parts if part), "warning"
    if handoff.stage == "ready":
        if handoff.role == "source":
            return HANDOFF_DELIVERED, handoff.world, "success"
        return HANDOFF_READY, "", "success"
    if handoff.stage == "superseded":
        return HANDOFF_SUPERSEDED, "", "neutral"
    error = handoff.error or "Nothing was lost. Try again."
    if handoff.retrying:
        return HANDOFF_RETRYING, error, "warning"
    return "The host change didn’t finish", error, "error"


class HandoffRow(QWidget):
    """One handover: what's happening, how far it is, and Retry or Open sharever.app when it helps."""

    def __init__(self, ctx, compact=False):
        super().__init__()
        self.ctx = ctx
        self.compact = compact
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        line = QHBoxLayout()
        line.setSpacing(10)
        self.dot = Dot("warning", 8)
        line.addWidget(self.dot)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label("", "row-title" if compact else "section", wrap=True)
        self.detail = label("", "small" if compact else "muted", wrap=True)
        words.addWidget(self.title)
        words.addWidget(self.detail)
        line.addLayout(words, 1)
        self.retry = button("Retry", self.do_retry, "secondary", "Refresh")
        line.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(line)
        self.activity = Activity("Host change in progress")
        layout.addWidget(self.activity)
        self.meter = Meter()
        self.meter.setAccessibleName("Host change progress")
        layout.addWidget(self.meter)
        self.handoff = None

    def do_retry(self):
        model = getattr(self.ctx, "handoff", None)
        if model is not None:
            self.retry.setEnabled(False)  # until the next status says how it went
            model.retry()

    def show_handoff(self, handoff):
        self.handoff = handoff
        title, detail, tone = handoff_words(handoff)
        self.title.setText(title)
        self.detail.setText(detail)
        show_if(self.detail, bool(detail))
        self.dot.set_tone(tone)
        moving = handoff.stage == "handing_off" or (handoff.stage == "failed" and handoff.retrying)
        show_if(self.activity, moving and (not self.compact or handoff.retrying))
        show_if(self.meter, handoff.stage == "progress")
        self.meter.set_value(handoff.done)
        show_if(self.retry, handoff.stage == "failed")
        self.retry.setEnabled(not handoff.retrying)
        self.retry.setToolTip("Connect is already trying again" if handoff.retrying else "Try the host change again now")
        self.setAccessibleName(" · ".join(part for part in (title, detail) if part))


class HandoffCard(QWidget):
    """Worlds moving between hosts: one row per handover, and whether this PC may be turned off."""

    def __init__(self, ctx, compact=False):
        super().__init__()
        self.ctx = ctx
        self.compact = compact
        frame, layout = card(kind="card", spacing=6 if compact else 10,
                             margins=(18, 12, 18, 12) if compact else (22, 18, 22, 18))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.eyebrow = label(HANDOFF_SLOGAN.upper() if not compact else HANDOFF_SLOGAN, "eyebrow")
        top.addWidget(self.eyebrow)
        top.addStretch()
        self.safe = Pill(SAFE_PILL, "success")
        self.safe.setToolTip("Your crew has a copy of your world, so turning off this PC won’t interrupt anyone.")
        top.addWidget(self.safe)
        layout.addLayout(top)
        self.list = QVBoxLayout()
        self.list.setSpacing(12 if compact else 14)
        layout.addLayout(self.list)
        self.rows = []
        self.transfers = TransferList(ctx, compact=compact, worlds=self.handoff_worlds)
        layout.addWidget(self.transfers)
        self.replica = label("", "small")
        show_if(self.replica, False)
        layout.addWidget(self.replica)

    def handoff_worlds(self):
        model = getattr(self.ctx, "handoff", None)
        return model.world_ids() if model is not None else None

    # The first row, for code that shows a single handover.
    def __getattr__(self, name):
        if name in ("title", "detail", "activity", "meter", "open", "retry", "dot"):
            rows = self.__dict__.get("rows") or []
            if rows:
                return getattr(rows[0], name)
        raise AttributeError(name)

    def refresh(self):
        model = getattr(self.ctx, "handoff", None)
        handoffs = model.rows() if model is not None else []
        safe = model.safe() if model is not None else False
        set_shown(self, bool(handoffs) or safe)
        if not handoffs and not safe:
            return
        show_if(self.transfers, bool(handoffs))
        if handoffs:
            self.transfers.refresh()
        while len(self.rows) < len(handoffs):
            row = HandoffRow(self.ctx, self.compact)
            if self.rows:
                self.list.addWidget(divider())
            self.list.addWidget(row)
            self.rows.append(row)
        for index, row in enumerate(self.rows):
            shown = index < len(handoffs)
            show_if(row, shown)
            if index > 0:
                line = self.list.itemAt(2 * index - 1).widget()
                if line is not None:
                    show_if(line, shown)
            if shown:
                row.show_handoff(handoffs[index])
        show_if(self.safe, safe)
        show_if(self.eyebrow, safe or any(item.stage == "ready" for item in handoffs))
        sent, count = model.replica() if model is not None else (None, 0)
        text = replica_text(sent, count) if not self.compact else ""
        self.replica.setText(text)
        show_if(self.replica, bool(text))


# World copies --------------------------------------------------------------------------------
class TransferRow(QWidget):
    """One world copy: which way it goes, its state, how much has moved and what's left."""

    def __init__(self, item):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.icon = QLabel()
        layout.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = label("", "row-title")
        top.addWidget(self.title)
        top.addStretch()
        self.dot = Dot("neutral", 7)
        top.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.state = label("", "small")
        top.addWidget(self.state)
        words.addLayout(top)
        self.meter = Meter(warn_above=None)
        words.addWidget(self.meter)
        self.detail = label("", "small")
        words.addWidget(self.detail)
        self.error = label("", "error", wrap=True)
        words.addWidget(self.error)
        layout.addLayout(words, 1)
        self.item = None
        self.show_item(item)

    def show_item(self, item):
        if item == self.item:
            return
        self.item = item
        sending = item["direction"] == "send"
        self.icon.setPixmap(icon("Upload" if sending else "Download", "secondary", 16).pixmap(16, 16))
        self.icon.setAccessibleName("Upload" if sending else "Download")
        self.title.setText(TRANSFER_TITLES[item["direction"]])
        word, tone = TRANSFER_WORDS[item["state"]]
        self.state.setText(word)
        self.dot.set_tone(tone)
        self.meter.set_value(item["bytes"] / item["size"] if item["size"] > 0 else None)
        self.meter.setAccessibleName(f"{self.title.text()} progress")
        self.detail.setText(transfer_detail(item))
        show_if(self.detail, bool(self.detail.text()))
        failed = item["state"] == "failed"
        self.error.setText(item["error"] if failed else "")
        show_if(self.error, bool(self.error.text()))
        self.setToolTip(transfer_tip(item))
        self.setAccessibleName(" · ".join(part for part in (
            self.title.text(), word, self.detail.text(), self.error.text()) if part))


class TransferList(QWidget):
    """The world copies on this PC, one row each, with the relay note when a copy goes through the relay.

    Finished copies leave on their own: a timer refreshes the list when the next one is due to go.
    """

    def __init__(self, ctx, compact=False, worlds=None):
        super().__init__()
        self.ctx = ctx
        self.worlds = worlds or (lambda: None)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8 if compact else 12)
        self.list = QVBoxLayout()
        self.list.setSpacing(8 if compact else 12)
        layout.addLayout(self.list)
        self.note = label(RELAY_COPY_NOTE, "small", wrap=True)
        show_if(self.note, False)
        layout.addWidget(self.note)
        self.rows = {}            # (transfer, direction) -> TransferRow
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self.refresh)
        set_shown(self, False)

    def items(self):
        model = getattr(self.ctx, "transfers", None)
        return model.rows(self.worlds()) if model is not None else []

    def refresh(self):
        model = getattr(self.ctx, "transfers", None)
        items = self.items()
        keys = [(item["transfer"], item["direction"]) for item in items]
        if keys != list(self.rows):
            while self.list.count():
                widget = self.list.takeAt(0).widget()
                if widget is not None:
                    widget.hide()  # gone from the screen now, not when Qt gets to deleting it
                    widget.deleteLater()
            self.rows = {}
            for key, item in zip(keys, items):
                row = TransferRow(item)
                self.list.addWidget(row)
                self.rows[key] = row
        else:
            for key, item in zip(keys, items):
                self.rows[key].show_item(item)
        show_if(self.note, bool(items) and model is not None and model.relay(items))
        set_shown(self, bool(items))
        wait = model.next_hide() if model is not None else None
        if wait is None:
            self.hide_timer.stop()
        else:
            self.hide_timer.start(int(wait * 1000) + 50)
        return items
