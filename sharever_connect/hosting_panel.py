"""A small Worlds panel backed by a serialized local hosting worker."""

import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from PySide6.QtCore import QObject, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QMessageBox, QProgressBar

from .ark_client_settings import LAN, preset_filter
from .ark_hosting import ArkHosting, Evidence, HOST_ERRORS, Phase
from .ark_join import (
    JOIN_WAIT, STEAM_LAUNCH, ClientState, JoinStage, active_steam_account, ark_client_state, check_client,
)
from .ark_worlds import MAPS
from . import power, uninstall
from .components import Toggle, button, label
from .game_discovery import discover
from .handover import with_seconds_left
from .local import Event
from .network_link import NetworkLink, guest_port_map, open_ark_port_map
from .pages import surface
from .preparation_io import PrepareError
from .server_preparation import RECEIPT, lock_policy
from .world_saves import SuspectSave

log = logging.getLogger("sharever_connect.hosting")
# "Then shut down this PC" waits until the stopped world's final save is packed and a heartbeat with finalSave
# reached sharever.app (contract 2.12), so the crew continues without the "hasn't arrived" choice. At most this
# long; then it shuts down anyway (the mark stays on disk and goes out at the next boot).
FINAL_SAVE_CAP = 10 * 60
SENDING_LAST_SAVE = "Sending the last save to sharever.app…"


PLAY_LOOK = 10        # seconds between two looks at how much an open ARK sends to a friend's world
PLAY_RATE = 10        # packets a second that only a player's connection reaches, never a Refresh of ARK's list
VISIT_UNUSED = 600   # seconds a visit may wait for ARK to open before Connect leaves it

class HostingJobs(QObject):
    observed = Signal(object)
    completed = Signal(object, str, bool)
    tidied = Signal(object, object)   # (world key, bytes freed) after Clean up old backups
    suspect_found = Signal(object)    # world_saves.SuspectSave: a start refused, its save looks damaged
    released = Signal(object)         # world key: a held copy was cleared ("It's fine, share it")
    changed = Signal()
    join_checked = Signal(object, object, object)
    join_observed = Signal(object, bool)
    network_seen = Signal(object)
    client_seen = Signal(object)
    client_now = Signal(object)   # the ARK game client on this PC, every poll (Join waits while it's open)
    crew_seen = Signal(object, object)
    assistant_seen = Signal(object, object)
    shutdown_pending = Signal(int)       # Windows shuts down in this many seconds (cancel_shutdown stops it)
    shutdown_cancelled = Signal()
    shutdown_waiting = Signal(str)       # the shutdown waits for the final save to go out first (this line)

    def __init__(self, paths, preparation, parent=None, *, diagnostics=None, managed_authorized=lambda: False,
                 network=None, network_firewall=None, crew=None, display_name=lambda: None,
                 assistant=None, preferences=None, power_off=None, unauthorized=None):
        """``network``: a factory for Sharever Network's supervisor (see network_link), or None for none.
        ``network_firewall``: Sharever Network's firewall rule (network_firewall.FirewallRule). Connect only
        asks Windows for it through allow_network_firewall().
        ``crew``: returns the crew's joinable worlds from sharever.app (network/joinable; blocking, run on
        its own thread), or None while that isn't available. ``display_name``: this PC's name for the crew.
        ``assistant``: assistant.AssistantClient for Ask Sharever (search, ask, help_feedback), or None.
        ``preferences``: returns the saved local.Preferences (or None); read for the idle auto-stop and
        "Then shut down this PC". ``power_off``: power.PowerOff, replaced in tests.
        ``unauthorized``: called when sharever.app refused this PC's token (HTTP 401) on a call of its own,
        so the device session checks the link right away (DeviceSession.check_now)."""
        super().__init__(parent)
        self.preparation = preparation
        self.state_dir = paths.state
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-host")
        self.engine = ArkHosting(paths.state / "ark-local-worlds.json", self.observed.emit)
        self.engine.window_shown = lambda: bool(getattr(self._saved_preferences(), "server_window", False))
        if diagnostics is not None:
            self.engine.on_launch = lambda report: diagnostics.record(Event.ARK_LAUNCH, launch=report)
        self.evidence = Evidence(process_running=None)
        self.worlds = ()
        self.web_worlds = ()          # worlds sharever.app runs here (Studio), shown but started from the site
        self._web_snapshot = ()
        self.busy = False
        self.web_notice = ""
        self.web_progress = None
        self.lock_waiting = ""   # "Waiting for … to finish…" while a step waits for the server folder
        self.start_failure = None  # {"step", "reason", "at", "worldId"}: the last web start step that failed here
        self.pending = 0
        self.closed = False
        self.diagnostics = diagnostics
        self.managed_authorized = managed_authorized
        self.join_id = None
        self.join_target = None
        self.join_again = False   # a Join for the world this PC is already in
        self.join_ports = None    # (port map, ARK can list it), worked out when ARK was open at Join
        self.play_seen = None     # (monotonic time, packets, busy looks in a row) while ARK was open at Join
        self.join_stage = None
        self.join_deadline = 0.0
        self.join_started = None
        self.steam_handoff_until = 0.0
        self.join_managed = False
        self.join_preflight = None
        self.guest_saw_client = False
        self.guest_since = 0.0           # monotonic time the visit began (a visit ARK never opened ends)
        self.handovers = ()
        self.replica = None              # replication.ReplicaState of the running world
        self.handover_retry = None       # set by CommandJobs: retries failed handover steps
        self.handover_safe = lambda: False
        self.network = (NetworkLink(network, self.network_seen.emit, network_firewall)
                        if network is not None else None)
        self.network_seen.connect(self._network_status, Qt.ConnectionType.QueuedConnection)
        self.display_name = display_name
        self.crew = crew
        self.crew_worlds = []            # [{worldId, name, hostName, running, ports, map}], from refresh_crew_worlds()
        self.transfer_samples = {}       # (transfer, direction) -> (monotonic time, bytes, bytes/s)
        self.crew_error = ""
        self.crew_fetching = False
        self.crew_next = 0.0
        self.crew_reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-crew") if crew else None
        self.crew_seen.connect(self._crew_received, Qt.ConnectionType.QueuedConnection)
        # Ask Sharever: calls run on their own threads and answer through the caller's callback.
        self.assistant = assistant
        self.assistant_reader = (ThreadPoolExecutor(max_workers=2, thread_name_prefix="sharever-ask")
                                 if assistant is not None else None)
        self.assistant_seen.connect(self._assistant_received, Qt.ConnectionType.QueuedConnection)
        self.client_seen.connect(self._client_seen, Qt.ConnectionType.QueuedConnection)
        self.client_now.connect(self._client_now, Qt.ConnectionType.QueuedConnection)
        # Then shut down this PC (power.py). Connected before any UI handler of ``completed``, so a
        # clean idle auto-stop has scheduled the shutdown before the UI hears the stop finished.
        self.preferences = preferences or (lambda: None)
        self.unauthorized = unauthorized or (lambda: None)
        # True / False once the device session says the PC is linked or not; None until then. With
        # ``link_wait`` (the app sets it) friends' worlds wait for that answer.
        self.link_state = None
        self.link_wait = False
        self.crew_retried = False   # one quiet retry after a 401, for a credential renewed meanwhile
        self.power = power_off or power.PowerOff()
        self.idle_stop = None            # world the idle auto-stop is saving and stopping now
        self.idle_stopped_at = None      # monotonic time a clean idle auto-stop finished
        self.shutdown_refused = ""       # why the last schedule_shutdown said no
        self.final_save_gate = None      # callable(world key, done(ok)) -> bool: CommandJobs.wait_final_save
        self._final_wait = None          # token while the shutdown waits for the final save
        uninstall.on_before_removal(self.prepare_removal)
        self.observed.connect(self._receive, Qt.ConnectionType.QueuedConnection)
        self.completed.connect(self._complete, Qt.ConnectionType.QueuedConnection)
        self.join_checked.connect(self._checked_join, Qt.ConnectionType.QueuedConnection)
        self.join_observed.connect(self._observe_join, Qt.ConnectionType.QueuedConnection)
        self.timer = QTimer(self)
        self.timer.setInterval(2500)
        self.timer.timeout.connect(self.poll)
        QTimer.singleShot(0, self, self.initialize)

    def notify_changed(self):
        """``changed``, now when nothing moves on screen, else once the motion ends (at most 500 ms later):
        the pages it refreshes read files and lay out rows, 40-90 ms that stalled any motion they fell in."""
        from .frame_clock import when_idle
        when_idle(("hosting changed", id(self)), self._emit_changed)

    def _emit_changed(self):
        try:
            self.changed.emit()
        except RuntimeError:   # gone while it waited
            pass

    def active(self):
        return self.busy or self.evidence.process_running

    def initialize(self):
        if not self.closed:
            self.submit(self.engine.restore)
            self.timer.start()

    def _receive(self, evidence):
        if self.network is not None:
            self._sync_host(evidence)
            evidence = replace(evidence, **self._network_fields(self.network.status))
        evidence = self._with_handover(evidence)
        before, self.evidence = self.evidence, evidence
        if self._moved(before, evidence):
            self.notify_changed()

    @staticmethod
    def _moved(before, after):
        """True when ``after`` differs from ``before`` in anything but the time it was read. Every poll (2.5 s)
        brings new evidence even with nothing running, and each ``changed`` refreshed every page and made the
        server mods look at the disk again: an idle window used 5-6 % of a core (22 Dec, build22)."""
        try:
            return replace(before, observed_at=None) != replace(after, observed_at=None)
        except Exception:   # noqa: BLE001 - when unsure, tell the pages
            return True

    @property
    def visit_target(self):
        """The friend's world as ARK sees it on this PC: the join target with the ports netd really
        mirrors here (moved aside while this PC hosts on the same ports), or the join target itself."""
        target = self.join_target
        if target is None or not target.remote or self.network is None:
            return target
        visit = self.network.status.world(target.world)
        if visit is None or not visit.local_ports:
            return target
        game, query = visit.local_port(target.game_port), visit.local_port(target.query_port)
        if (game, query) == (target.game_port, target.query_port):
            return target
        try:
            return replace(target, game_port=game, query_port=query)
        except ValueError:
            return target

    # Transfers for the UI ----------------------------------------------------------------------------
    def _network_fields(self, status):
        return {"network": self._named(status), "transfers": self._timed(status.transfers if status else ())}

    def _timed(self, transfers):
        """``transfers`` with seconds_left, from the rate seen between status reads (netd paces relay
        transfers at 12 Mbit/s, which is the estimate until a rate has been seen)."""
        from .network_link import RELAY_RATE

        now = time.monotonic()
        samples, timed = {}, []
        for item in transfers:
            key = (item["transfer"], item["direction"])
            previous = self.transfer_samples.get(key)
            rate = previous[2] if previous else None
            if previous and now - previous[0] >= 1 and item["bytes"] > previous[1]:
                seen = (item["bytes"] - previous[1]) / (now - previous[0])
                rate = seen if rate is None else 0.7 * rate + 0.3 * seen
                samples[key] = (now, item["bytes"], rate)
            else:
                samples[key] = previous if previous and item["bytes"] == previous[1] else (now, item["bytes"], rate)
            left = None
            if item["state"] in ("waiting", "running", "verifying") and item["size"] > item["bytes"]:
                left = round((item["size"] - item["bytes"]) / (rate or RELAY_RATE))
            timed.append(dict(item, seconds_left=left))
        self.transfer_samples = samples
        return tuple(timed)

    # Names for the UI ------------------------------------------------------------------------------
    def _named(self, status):
        """``status`` with world_name/host_name filled in from local worlds, the join target and the crew list."""
        if status is None or not status.worlds:
            return status
        named = []
        for world in status.worlds:
            key = uuid.UUID(world.world).hex
            crew = next((item for item in self.crew_worlds if item["worldId"] == world.world), None)
            if world.role == "host":
                local = self.engine.worlds.get(key)
                name = local.title if local is not None else crew["name"] if crew else None
                host = self._self_name()
            else:
                target = self.join_target if self.join_target is not None and self.join_target.remote else None
                name = (crew["name"] if crew else None) or (
                    target.session if target is not None and uuid.UUID(target.world).hex == key else None)
                host = (crew["hostName"] if crew and crew["hostName"] else None) or world.host_name
            named.append(replace(world, world_name=world.world_name or name, host_name=host))
        return replace(status, worlds=tuple(named))

    def _self_name(self):
        try:
            name = self.display_name()
        except Exception:
            name = None
        return name[:40] if isinstance(name, str) and name.strip() else None

    # Crew worlds -----------------------------------------------------------------------------------
    def refresh_crew_worlds(self, force=False):
        """Ask sharever.app for the crew's joinable worlds, on its own thread. Returns False when it can't now
        (no source, already asking, or asked in the last few seconds unless ``force``); the list lands in
        ``crew_worlds``."""
        if self.closed or self.crew_reader is None or self.crew_fetching or self.link_state is False:
            return False
        if self.link_state is None and self.link_wait:
            return False   # not until this PC's link is confirmed: an early call only earns a 401 at startup
        if not force and time.monotonic() < self.crew_next:
            return False
        self.crew_fetching = True
        self.crew_next = time.monotonic() + 5

        def read():
            try:
                self.crew_seen.emit(self.crew(), None)
            except Exception as error:
                self.crew_seen.emit(None, error)

        self.crew_reader.submit(read)
        return True

    def device_linked(self, linked):
        """This PC was linked to Sharever (again) or lost its link: fetch friends' worlds right away, or
        say why the list can't load instead of a generic error."""
        if self.closed:
            return
        self.link_state = bool(linked)
        if linked:
            self.refresh_crew_worlds(force=True)
            return
        self.crew_worlds = []
        self.crew_error = CREW_UNLINKED
        if self.evidence.process_running:
            # Never stopped for this: the world keeps running and saving here. Say what changed.
            self.web_notice = ("This PC was signed out of Sharever while your world is running. It keeps running "
                               "here, but sharever.app can’t control it and friends can’t join through Sharever "
                               "until you sign in again. Use Save and stop when you’re done.")
        self.notify_changed()

    def _crew_received(self, items, error):
        self.crew_fetching = False
        if self.closed:
            return
        if error is None and items is not None and not isinstance(items, (list, tuple)):
            error = ValueError("bad_answer")
        if error is not None or items is None:
            code, status = crew_error_code(error)
            if code == "unauthorized" and status == 401 and not self.crew_retried:
                # Right after start the credential is often being renewed: one quiet retry a moment later
                # instead of a "Sign in" flash and a log line.
                self.crew_retried = True
                self.crew_next = time.monotonic() + 3
                QTimer.singleShot(3000, self, lambda: self.refresh_crew_worlds(force=True))
                return
            self.crew_error = crew_error_message(code, status)
            if self.diagnostics is not None:
                self.diagnostics.record(Event.CREW_WORLDS_FAILED, code=code, status=status)
            log.warning("Friends' worlds failed: %s %s", code, status or "")
            if code == "unauthorized" and status == 401:
                self.unauthorized()    # the site refused the token itself: the PC may be unlinked
            # A missing link won't fix itself in 10 s; everything else is worth another try soon.
            self.crew_next = time.monotonic() + (30 if code == "unauthorized" else 10)
        else:
            self.crew_worlds = crew_worlds(items)
            self.crew_error = ""
            self.crew_retried = False
            self.crew_next = time.monotonic() + 30
        if self.network is not None:
            self.evidence = self._with_handover(replace(self.evidence, **self._network_fields(self.network.status)))
        self.notify_changed()

    # Ask Sharever ------------------------------------------------------------------------------------
    # The Help page's EngineHelpBackend calls these. Callbacks run on the UI thread with
    # (status, doc): the HTTP status, 0 when no answer came back, and the JSON reply or None.
    # Questions, answers and context are never logged.
    def can_ask(self):
        return self.assistant is not None and self.assistant.device_token() is not None

    def search(self, query, callback=lambda status, doc: None):
        """Search the help pages. Returns False (and never calls back) when it can't run now."""
        return self._assistant_job(lambda: self.assistant.search(query), callback)

    def ask(self, question, context=None, conversation_id=None, callback=lambda status, doc: None):
        """Ask the assistant. ``context`` comes from assistant.build_context and is checked again."""
        return self._assistant_job(lambda: self.assistant.ask(question, context, conversation_id), callback)

    def help_feedback(self, conversation_id, helpful):
        """Whether an answer helped. Fire and forget."""
        return self._assistant_job(lambda: self.assistant.feedback(conversation_id, helpful), lambda *reply: None)

    def admin(self, command, callback=lambda result, problem: None):
        """Run an admin command (Players card) on the hosting thread. callback(result, problem text or "")
        on the UI thread. Returns False (and never calls back) while a start or stop runs."""
        if self.closed or self.busy:
            return False

        def run():
            try:
                reply = (self.engine.local_admin(command), "")
            except HOST_ERRORS as error:
                reply = (None, str(error) if isinstance(error, PrepareError)
                         else "The server didn’t answer. Try again in a moment.")
            except Exception:
                reply = (None, "The server didn’t answer. Try again in a moment.")
            self.assistant_seen.emit(callback, reply)

        try:
            self.worker.submit(run)
        except RuntimeError:
            return False
        return True

    def world_details(self):
        """{"modIds", "settings"} of the running (or last shown) world for the Help page's context.

        Settings are read from the world's own GameUserSettings.ini and Game.ini and are already
        allowlisted (gameplay numbers and switches only, assistant.clean_settings); never a password,
        name, message, port or path. Empty when there is no world or its files can't be read.
        """
        from .ark_studio_config import SAFE_INI_SIZE, Ini, decode_ini
        from .assistant import MOD_ID, MOD_LIMIT, clean_settings

        evidence = self.evidence
        run = self.engine.run
        key = run.world if run is not None else evidence.world
        world = self.engine.worlds.get(key) if key else None
        mods = evidence.studio_mods.mods if evidence.studio_mods is not None and evidence.world == key else ()
        details = {"modIds": [mod for mod in mods if isinstance(mod, str) and MOD_ID.fullmatch(mod)][:MOD_LIMIT],
                   "settings": {}}
        if world is None:
            return details
        found, repeated = {}, set()
        for name in ("GameUserSettings.ini", "Game.ini"):
            path = world.server / "ShooterGame/Saved/Config/WindowsServer" / name
            try:
                with path.open("rb") as source:
                    raw = source.read(SAFE_INI_SIZE + 1)
                if len(raw) > SAFE_INI_SIZE:
                    continue
                lines = Ini(decode_ini(raw)[0]).lines
            except Exception:
                continue
            for line in lines:
                if line.key:
                    folded = line.key.casefold()
                    if folded in found or folded in repeated:
                        repeated.add(folded)
                        found.pop(folded, None)
                    else:
                        found[folded] = line.value.strip()
        details["settings"] = clean_settings(found)
        return details

    def _assistant_job(self, work, callback):
        if self.closed or self.assistant_reader is None:
            return False

        def run():
            try:
                reply = work()
            except Exception:
                reply = (0, None)
            self.assistant_seen.emit(callback, reply)

        try:
            self.assistant_reader.submit(run)
        except RuntimeError:
            return False
        return True

    def _assistant_received(self, callback, reply):
        if self.closed:
            return
        try:
            callback(*reply)
        except Exception as error:
            log.warning("The Help page could not take a reply (%s)", type(error).__name__)  # no text: it may quote the question

    # Host handover for the UI ----------------------------------------------------------------------
    @property
    def handoff(self):
        """The handover the UI shows now (views.state.Handoff), or None. Active ones first."""
        from .views.state import Handoff

        statuses = self.handovers
        if not statuses:
            return None
        status = next((item for item in reversed(statuses) if item.state not in ("superseded",)), statuses[-1])
        key = uuid.UUID(status.world).hex
        local = self.engine.worlds.get(key)
        crew = next((item for item in self.crew_worlds if item["worldId"] == status.world), None)
        name = local.title if local is not None else crew["name"] if crew else ""
        if status.state == "failed":
            return Handoff("failed", name, error=status.error)
        if status.state in ("ready", "delivered"):
            return Handoff("ready", name, step=status.message)
        if status.state == "superseded":
            return Handoff("superseded", name, step=status.message)
        if status.state in ("sending", "fetching") and status.progress is not None:
            left = with_seconds_left((status,), self.evidence.transfers)[0].seconds_left
            return Handoff("progress", name, step=status.message, done=status.progress, seconds_left=left)
        return Handoff("handing_off", name, step=status.message)

    def set_handovers(self, statuses):
        """Host handover statuses (handover.HandoverStatus) from CommandJobs, shown as evidence.handovers."""
        if self.closed:
            return
        self.handovers = tuple(statuses)
        self.evidence = self._with_handover(self.evidence)
        self.notify_changed()

    def set_replica(self, state):
        """Crew replication state (replication.ReplicaState) from CommandJobs."""
        if self.closed:
            return
        self.replica = state
        self.evidence = self._with_handover(self.evidence)
        self.notify_changed()

    def _with_handover(self, evidence):
        replica = self.replica
        same = replica is not None and evidence.world is not None and replica.world is not None and (
            uuid.UUID(replica.world).hex == evidence.world)
        return replace(evidence, handovers=with_seconds_left(self.handovers, evidence.transfers),
                       replica_last_sent=replica.last_sent if same else None,
                       replica_targets=replica.targets if same else (),
                       safe_to_shutdown=bool(self.handover_safe()) and evidence.process_running is not True)

    def retry_handoff(self):
        """Try a failed host handover step again now. Returns False when there is nothing to retry."""
        if self.closed or self.handover_retry is None:
            return False
        return bool(self.handover_retry())

    # Sharever Network --------------------------------------------------------------------------
    @staticmethod
    def network_world(key):
        """The Sharever world id of a local world (its key is the id's hex form)."""
        return str(uuid.UUID(hex=key))

    def _sync_host(self, evidence):
        """Share a Live world's game ports; stop sharing once its server is gone."""
        target = evidence.join_target
        if (evidence.process_running is True and evidence.phase in (Phase.READY, Phase.PLAYING)
                and target is not None and not target.remote):
            self.network.host(self.network_world(target.world), target.game_port, target.query_port)
        elif evidence.process_running is False:
            self.network.stop_host()

    def _network_status(self, status):
        if self.closed:
            return
        if getattr(status, "unauthorized", False):
            self.unauthorized()    # throttled by the device session; it checks the link right away
        before = self.evidence
        self.evidence = self._with_handover(replace(before, **self._network_fields(status)))
        self._follow_remote_join()
        # netd's status is read every poll too: the pages hear of it only when it moved.
        seen, self._status_seen = getattr(self, "_status_seen", None), status
        if self._moved(before, self.evidence) or seen != status:
            self.notify_changed()

    def _follow_remote_join(self):
        target = self.join_target
        if target is None or not target.remote or self.join_stage not in (
                JoinStage.IN_GAME, JoinStage.OPEN_CONNECTING, JoinStage.IN_OPEN_ARK):
            return
        status = self.network.status
        visit = status.world(self.network.guest_world) if self.network.guest_world else None
        if status.state == "error":
            self.network.leave()
            self._join_status(JoinStage.NETWORK_UNAVAILABLE)
        elif self.join_stage is not JoinStage.IN_GAME:
            self._follow_open_ark(visit)
        elif visit is not None and visit.game_traffic == "on" and visit.active_game_sessions > 0:
            self._join_status(JoinStage.CONNECTED)
        elif time.monotonic() >= self.join_deadline:
            # The friend's world stays mirrored: ARK may still be loading.
            self._join_status(JoinStage.JOIN_UNCONFIRMED if visit is not None and visit.members_connected
                              else JoinStage.NETWORK_UNAVAILABLE)

    def _follow_open_ark(self, visit):
        """ARK was open at Join: the steps come once the world answers here, and stay until the player is in it.
        There is no time limit on them (0.5.2): the player does them at their own pace."""
        if visit is None:
            return
        if self._playing(visit):
            self._join_status(JoinStage.CONNECTED)
        elif self.join_stage is JoinStage.OPEN_CONNECTING:
            if visit.game_traffic == "on" and visit.members_connected:
                self._join_status(JoinStage.IN_OPEN_ARK)
            elif time.monotonic() >= self.join_deadline:
                self._join_status(JoinStage.NETWORK_UNAVAILABLE)

    def _playing(self, visit):
        """Whether this PC plays there. A Refresh of ARK's list opens a session too, but carries only a few packets;
        a player's connection carries many every second."""
        if visit.game_traffic != "on" or not visit.active_game_sessions:
            self.play_seen = None
            return False
        if visit.game_packets is None:
            return True   # this netd doesn't count them
        now = time.monotonic()
        if self.play_seen is None or visit.game_packets < self.play_seen[1]:
            self.play_seen = (now, visit.game_packets, 0)
            return False
        since, packets, looks = self.play_seen
        if now - since < PLAY_LOOK:
            return False
        looks = looks + 1 if (visit.game_packets - packets) / (now - since) >= PLAY_RATE else 0
        self.play_seen = (now, visit.game_packets, looks)
        return looks >= 2

    def allow_network_firewall(self):
        """Ask Windows (one UAC prompt) for the "Sharever Network" firewall rule.

        The UI calls this after explaining why, when ``evidence.network.firewall`` is "needs_permission"
        or "declined" (a retry). Returns False when there is nothing to ask. The answer shows up as
        ``evidence.network.firewall`` ("asking", then "ok" or "declined"). Sharever Network runs either
        way; without the rule friends may connect through Sharever's relay only.
        """
        if self.network is None or self.closed:
            return False
        return self.network.allow_firewall()

    def prepare_removal(self):
        """Remove Sharever Connect is about to delete Connect's folders (uninstall.run's
        ``before_removal``; runs on the removal thread). World copies that break now are cancelled
        quietly, and Sharever Network stops so it no longer writes into those folders."""
        network = self.network
        if network is None:
            return
        network.quiet_transfers()
        network.close()

    @property
    def ark_client_open(self):
        """True while ARK (the game) runs on this PC, as of the last poll."""
        return getattr(self, "ark_client", None) not in (None, ClientState.CLOSED)

    def _client_now(self, state):
        if self.closed or state is getattr(self, "ark_client", None):
            return
        self.ark_client = state
        self.notify_changed()   # Join turns off or back on

    def _client_seen(self, state):
        """While mirroring a friend's world: leave once ARK has closed again."""
        if self.closed or self.network is None or not self.network.guest:
            return
        if state is ClientState.CLOSED:
            now = time.monotonic()
            if self.guest_saw_client and now >= self.steam_handoff_until:
                self.leave_friend()
            elif not self.guest_saw_client and not self.joining and now - self.guest_since >= VISIT_UNUSED:
                # ARK never opened for this visit (0.4.8: a visit left over held this PC "visiting" and
                # every crew save waited "until you leave the world you're visiting").
                self.leave_friend()
        else:
            self.guest_saw_client = True

    def local_ports(self):
        """UDP ports this PC's own world uses (ARK's defaults while they aren't known yet)."""
        evidence = self.evidence
        if evidence.process_running is not True:
            return set()
        target = evidence.join_target
        if target is not None and not target.remote:
            return set(target.remote_ports)
        if evidence.local_port is not None and evidence.local_query_port is not None:
            return {evidence.local_port, evidence.local_port + 1, evidence.local_query_port}
        return {7777, 7778, 27015}

    def _complete(self, worlds, error, action):
        self.pending -= 1
        if action:
            self.busy = False
        moved = (action or error or not getattr(self, "_completed_once", False) or worlds != self.worlds
                 or self._web_snapshot != self.web_worlds)
        self._completed_once = True
        self.worlds = worlds
        self.web_worlds = self._web_snapshot
        if moved:   # a poll that found the same worlds changes nothing the pages show
            self.notify_changed()
        if action and self.idle_stop is not None:
            world, self.idle_stop = self.idle_stop, None
            if not error:
                self.idle_stopped_at = time.monotonic()
                self.shutdown_after_final_save(world)

    def _later(self, seconds, callback):
        QTimer.singleShot(int(seconds * 1000), self, callback)

    def shutdown_after_final_save(self, world):
        """After a clean idle auto-stop: the countdown starts once the final save went out (FINAL_SAVE_CAP at
        most), at once when there's nothing to send or the shutdown is off. No polling here: the gate answers."""
        prefs, gate = self._saved_preferences(), self.final_save_gate
        if not callable(gate) or prefs is None or not prefs.auto_shutdown_pc:
            self.schedule_shutdown(power.DELAY)
            return
        token = self._final_wait = object()

        def done(ok=False):
            if self._final_wait is not token:
                return   # cancelled, or answered already
            self._final_wait = None
            log.info("Shutdown after the automatic stop: %s", "the final save went out" if ok else
                     "going ahead without the final save on sharever.app (it goes out at the next start)")
            self.schedule_shutdown(power.DELAY)

        try:
            waiting = bool(gate(world, done))
        except Exception:   # noqa: BLE001  never keep the PC on because of a check
            log.exception("The final save couldn’t be checked before the shutdown")
            waiting = False
        if not waiting:
            done()
            return
        if self._final_wait is token:
            self.shutdown_waiting.emit(SENDING_LAST_SAVE)
            self._later(FINAL_SAVE_CAP, done)

    # Then shut down this PC -------------------------------------------------------------------
    def _saved_preferences(self):
        try:
            return self.preferences()
        except Exception:  # noqa: BLE001 - unreadable preferences: treated as off
            return None

    def _idle_world(self):
        """The running world when the idle auto-stop is due for it now, else None. A Save and stop the
        owner asked for themselves never counts, so it never shuts the PC down."""
        prefs, evidence = self._saved_preferences(), self.evidence
        if prefs is None or not prefs.auto_stop or evidence.process_running is not True or evidence.players != 0:
            return None
        if evidence.world is None or prefs.idle_world != evidence.world or prefs.idle_since is None:
            return None
        if time.time() - prefs.idle_since < prefs.auto_stop_minutes * 60 - 30:
            return None
        return evidence.world

    def schedule_shutdown(self, seconds=power.DELAY):
        """Ask Windows to shut down in ``seconds`` with its own warning. Refused (False) unless a clean idle
        auto-stop just finished, "Then shut down this PC" is on, and no handoff, world copy or visit to a
        friend's world still needs this PC. True when the countdown runs (also when it already did)."""
        prefs = self._saved_preferences()
        verified = (self.idle_stopped_at is not None
                    and time.monotonic() - self.idle_stopped_at < 600 + FINAL_SAVE_CAP)
        visiting = self.network is not None and bool(self.network.guest)
        decision = power.after_auto_stop(bool(prefs is not None and prefs.auto_shutdown_pc), stop_verified=verified,
                                         evidence=self.evidence, visiting=visiting)
        self.shutdown_refused = decision.reason
        if not decision.go:
            log.info("No shutdown after the automatic stop: %s", decision.reason)
            return False
        if self.power.state == "pending":
            return True
        if not self.power.start(seconds):
            self.shutdown_refused = "Windows didn’t accept the shutdown, so your PC stays on."
            return False
        self.shutdown_pending.emit(int(seconds))
        return True

    def cancel_shutdown(self):
        """Stop Windows' shutdown countdown. True when nothing is counting down any more."""
        if self._final_wait is not None:   # still waiting for the final save: no countdown runs yet
            self._final_wait = None
            self.idle_stopped_at = None
            self.shutdown_cancelled.emit()
            return True
        pending = self.power.state == "pending"
        if not self.power.cancel():
            return False
        self.idle_stopped_at = None
        if pending:
            self.shutdown_cancelled.emit()
        return True

    def _lock_wait(self, text):
        """Shown while a step waits for the server folder (worker thread: the UI reads it on changed)."""
        if text != getattr(self, "lock_waiting", ""):
            self.lock_waiting = text
            self.notify_changed()

    def submit(self, operation, *, action=False):
        if self.closed or self.busy or (self.pending and not action):
            return False
        self.pending += 1
        self.busy = action
        if action:   # a poll (busy stays off) shows nothing new until it is answered
            self.notify_changed()

        def run():
            try:
                # A step the player asked for waits for a busy server folder (and says so) instead of failing.
                with lock_policy("a step in Connect", wait=action, report=self._lock_wait if action else None):
                    operation()
            except HOST_ERRORS as error:
                # Preserve raw vendor output, paths, and credentials inside the worker.
                problem = str(error) if isinstance(error, PrepareError) else (
                    "Connect couldn’t finish that server step. Check that ARK and your storage drive are available, "
                    "then try again.")
                self.engine.observe()
            except Exception:   # noqa: BLE001 - anything else must still end the step, or busy stays on for good
                log.exception("A server step failed unexpectedly")
                problem = ("Connect couldn’t finish that server step. Check that ARK and your storage drive are "
                           "available, then try again.")
                try:
                    self.engine.observe()
                except Exception:   # noqa: BLE001
                    pass
            else:
                problem = ""
            suspect = getattr(self.engine, "suspect_save", None)
            if isinstance(suspect, SuspectSave):
                self.engine.suspect_save = None
                self.suspect_found.emit(suspect)   # before completed: the question comes with the step's end
            self.lock_waiting = ""
            every = tuple(self.engine.worlds.values())
            self._web_snapshot = tuple(world for world in every if world.studio)
            self.completed.emit(tuple(world for world in every if not world.studio), problem, action)

        self.worker.submit(run)
        return True

    def poll(self):
        target = self.join_target
        remote = target is not None and target.remote
        attempt = self.join_id if self.join_stage is JoinStage.IN_GAME and not remote else None
        guest = self.network is not None and self.network.guest
        if self.network is not None:
            self.network.refresh()
            self._follow_remote_join()

        def observe():
            self.engine.observe()
            try:
                state = ark_client_state()
            except HOST_ERRORS:
                state = None
            if state is not None:
                self.client_now.emit(state)
                if guest:
                    self.client_seen.emit(state)
            if attempt is not None:
                confirmed = False
                try:
                    if ark_client_state() is ClientState.OPEN:
                        confirmed = self.engine.joined_account(target, active_steam_account())
                except HOST_ERRORS:
                    pass
                self.join_observed.emit(attempt, confirmed)

        self.submit(observe)

    @property
    def joining(self):
        return self.join_stage in (JoinStage.CHECKING, JoinStage.IN_GAME, JoinStage.OPEN_CONNECTING)

    def _join_status(self, stage):
        self.join_stage = stage
        if self.diagnostics is not None:
            self.diagnostics.record(Event.ARK_JOIN, join_attempt=self.join_id, join_stage=stage)
        self.notify_changed()

    def request_join(self):
        """Open ARK through Steam and watch for this PC's Steam account on the server's roster.

        The player picks the world in ARK's LAN list; Connect never injects a
        connect command or a Steam invite.
        """
        target = self.evidence.join_target
        if self.joining or self.closed or self.busy or target is None:
            return
        self.join_id, self.join_target = uuid.uuid4(), target
        self.join_started = time.monotonic()  # for the elapsed time shown while waiting
        if self.evidence.studio_mods is not None and not self.managed_authorized():
            self._join_status(JoinStage.NOT_AUTHORIZED)
            return
        self._join_status(JoinStage.CHECKING)
        attempt = self.join_id

        def preflight():
            client = None
            try:
                inventory = discover()
                problem = check_client(inventory) or self.engine.check_join_target(target)
                if problem is None:
                    client = ark_client_state()
                    if client is ClientState.CLOSED:
                        # ARK opens on its LAN list with this world in it; the player clicks Join.
                        preset_filter(inventory.installations, LAN, self.state_dir)
            except HOST_ERRORS:
                problem = JoinStage.SERVER_NOT_READY
            self.join_checked.emit(attempt, problem, client)

        self.join_preflight = self.worker.submit(preflight)

    def request_join_friend(self, target):
        """Join a friend's world on another PC through Sharever Network.

        ``target`` is a remote JoinTarget (the Sharever world id, its LAN name and the host's
        ports). Connect mirrors the world here, sets ARK's LAN filter and opens ARK; the player
        picks "<name> [Sharever]" in the LAN list. With ARK already open (0.5.2) it only mirrors the world:
        ARK's next Refresh lists it, and the steps say so.
        """
        if self.network is None or not target.remote or self.closed:
            return False
        again = self.network.guest_world is not None and str(self.network.guest_world).lower() == str(
            target.world).lower()
        if not again and (self.joining or self.network.guest_world is not None and self.ark_client_open):
            return False   # one world at a time: another world's visit isn't cut under an open game
        # Join again for the world this PC is already in (0.4.9): the same steps, the same network session
        # (network.join with the same world keeps it), ARK opened or brought to the front.
        self.join_again = again
        if again:
            log.info("Join again: this PC is already in this world's network; the same session is used (code J07)")
        self.join_id, self.join_target = uuid.uuid4(), target
        self.join_started = time.monotonic()
        self.join_ports = None
        self._join_status(JoinStage.CHECKING)
        attempt = self.join_id

        def preflight():
            client = None
            try:
                inventory = discover()
                problem = check_client(inventory)
                if problem is None:
                    client = ark_client_state()
                    if client is ClientState.CLOSED:
                        preset_filter(inventory.installations, LAN, self.state_dir)
                    else:
                        # The session this PC already has for the world keeps its ports.
                        kept = self.network.guest_session if again else None
                        self.join_ports = ((kept[2], True) if kept and tuple(kept[1]) == tuple(target.remote_ports)
                                           else open_ark_port_map(target.remote_ports, self.local_ports()))
            except HOST_ERRORS:
                problem = JoinStage.CLIENT_NOT_FOUND
            self.join_checked.emit(attempt, problem, client)

        self.join_preflight = self.worker.submit(preflight)
        return True

    def leave_friend(self):
        """Stop mirroring a friend's world. This PC's own world, if Live, stays shared."""
        if self.network is None:
            log.info("Leave world: Sharever Network isn’t set up here (code V02)")
            return False
        left = self.network.leave()
        log.info("Leave world: %s (code %s)", "left the friend’s world" if left else "no visit was running",
                 "V00" if left else "V01")
        self.guest_saw_client = False
        if ((self.joining or self.join_stage is JoinStage.IN_OPEN_ARK)
                and self.join_target is not None and self.join_target.remote):
            self._join_status(JoinStage.CANCELLED)
        return True

    def _checked_join(self, attempt, problem, client):
        if self.closed or attempt != self.join_id or self.join_stage is not JoinStage.CHECKING:
            return
        if self.join_target is not None and self.join_target.remote:
            self._checked_remote_join(problem, client)
            return
        if problem is None:
            if self.busy or self.evidence.join_target != self.join_target:
                problem = JoinStage.WORLD_CHANGED
            elif self.evidence.studio_mods is not None and not self.managed_authorized():
                problem = JoinStage.NOT_AUTHORIZED
        if problem is not None:
            self._join_status(problem)
            return
        self.join_managed = self.evidence.studio_mods is not None
        now = time.monotonic()
        if client is ClientState.CLOSED and now >= self.steam_handoff_until:
            if not QDesktopServices.openUrl(QUrl(STEAM_LAUNCH)):
                self._join_status(JoinStage.STEAM_UNAVAILABLE)
                return
            # Don't ask Steam again while it is still starting ARK.
            self.steam_handoff_until = now + 90
        self.join_deadline = now + JOIN_WAIT
        self._join_status(JoinStage.IN_GAME)

    def _checked_remote_join(self, problem, client):
        if problem is not None:
            self._join_status(problem)
            return
        target = self.join_target
        self.join_managed = False
        open_ark = client is not ClientState.CLOSED
        ports, listed = self.join_ports if open_ark and self.join_ports else (
            guest_port_map(target.remote_ports, self.local_ports()), True)
        if not listed:
            log.info("Join: ARK is open and no port its LAN search asks is free (code J09)")
            self._join_status(JoinStage.NO_LAN_PORT)
            return
        self.guest_saw_client = open_ark
        self.guest_since = time.monotonic()
        self.network.join(target.world, target.remote_ports, ports)
        if self.network.status.state == "error":
            self._join_status(JoinStage.NETWORK_UNAVAILABLE)
            return
        now = time.monotonic()
        self.join_deadline = now + JOIN_WAIT
        if open_ark:
            self.play_seen = None
            self._join_status(JoinStage.OPEN_CONNECTING)
            self._follow_remote_join()   # already connected to it: the steps come right away
            return
        if now >= self.steam_handoff_until:
            if not QDesktopServices.openUrl(QUrl(STEAM_LAUNCH)):
                self.network.leave()
                self._join_status(JoinStage.STEAM_UNAVAILABLE)
                return
            self.steam_handoff_until = now + 90
        self._join_status(JoinStage.IN_GAME)

    def _observe_join(self, attempt, confirmed):
        if self.closed or attempt != self.join_id or self.join_stage is not JoinStage.IN_GAME:
            return
        if self.evidence.process_running is False or self.evidence.world != self.join_target.world:
            self._join_status(JoinStage.WORLD_CHANGED)
        elif self.join_managed and not self.managed_authorized():
            self._join_status(JoinStage.NOT_AUTHORIZED)
        elif confirmed:
            self.steam_handoff_until = 0
            self._join_status(JoinStage.JOINED)
        elif time.monotonic() >= self.join_deadline:
            self._join_status(JoinStage.JOIN_UNCONFIRMED)

    def cancel_join(self):
        if self.joining:
            if self.join_target is not None and self.join_target.remote and self.network is not None:
                self.network.leave()
                self.guest_saw_client = False
            self._join_status(JoinStage.CANCELLED)

    def start(self, key, map_name, *, allow_steam_family_sharing=None):
        if self.preparation.busy or self.active() is not False:
            return False
        root, manual = self.preparation.root, tuple(self.preparation.manual)
        return self.submit(lambda: self.engine.start(root, key, map_name, manual=manual,
                                                     allow_steam_family_sharing=allow_steam_family_sharing), action=True)

    def save(self, *, stop=False):
        idle = self._idle_world() if stop else None
        submitted = self.submit(lambda: self.engine.save(stop=stop), action=True)
        if submitted:
            self.idle_stop = idle
        return submitted

    def emergency_stop(self):
        return self.submit(self.engine.emergency_stop, action=True)

    def quiet_start(self):
        try:
            return bool(self.engine.quiet_start())
        except Exception:   # noqa: BLE001 - an unreadable log folder: no offer
            return False

    def dismiss_note(self):
        return self.submit(self.engine.dismiss_note, action=True)

    start_stopper = None   # set by Connect: stops a web start under way (CommandJobs.stop_start)

    def stop_starting(self):
        """Stop starting, from Hosting or the Worlds start card: the web start under way ends as a clean
        failure; a world ARK still loads without one (a local start) is ended directly. Never a loaded world."""
        if callable(self.start_stopper) and self.start_stopper():
            return True
        return self.submit(self.engine.cancel_start, action=True)

    @property
    def console_visible(self):
        return bool(getattr(self.engine, "console_visible", False))

    def server_log(self):
        """The end of ARK's own log for the world here, passwords hidden ("" before ARK writes one)."""
        return self.engine.server_log()

    def show_console(self, show=True):
        """Show or hide the server's own console window (a job: it finds the window on the worker)."""
        if not self.evidence.process_running:
            return False
        return self.submit(lambda: self.engine.show_console(show))

    def snapshots(self, world):
        """Verified saved copies of a local world, newest first ([] when unavailable)."""
        try:
            return self.engine.snapshots(world)
        except HOST_ERRORS:
            return []

    def restore(self, world, seq):
        """Restore a saved copy as a hosting job. Refused while a world runs or another job is busy."""
        if self.active() is not False:
            return False
        return self.submit(lambda: self.engine.restore_snapshot(world, seq), action=True)

    def go_back(self, world, seq):
        """Go back to an earlier save as a hosting step (off the UI thread): the current save is kept as a backup
        first. Refused while a world runs or another step is busy."""
        if self.preparation.busy or self.active() is not False:
            return False
        return self.submit(lambda: self.engine.go_back(world, seq), action=True)

    def restore_damaged(self, world, seq, *, start=False):
        """Start from the newest good copy: put copy ``seq`` back over a save that looks damaged (the damaged
        one is kept as a held copy first), then, with ``start`` (a local world), start it in the same step."""
        if self.preparation.busy or self.active() is not False:
            return False
        root, manual = self.preparation.root, tuple(self.preparation.manual)

        def run():
            self.engine.restore_damaged(world, seq)
            if start:
                self.engine.start(root, world, None, manual=manual)
        return self.submit(run, action=True)

    def set_held(self, world, seq, held=False):
        """Clear (or set) a copy's hold as a step; ``released`` tells replication when one is cleared."""
        def run():
            self.engine.set_held(world, seq, held)
            if not held:
                self.released.emit(world)
        return self.submit(run, action=True)

    def tidy_backups(self, world):
        """Clean up old backups of ``world`` (a key) as a step; ``tidied`` says how much space it freed."""
        return self.submit(lambda: self.tidied.emit(world, self.engine.tidy_backups(world)), action=True)

    def delete_world(self, world):
        """Delete a stopped world as a hosting job; its saves are kept as a backup first."""
        if self.active() is not False:
            return False
        return self.submit(lambda: self.engine.delete_world(world), action=True)

    def deleted_worlds(self):
        """Deleted worlds that can still come back: [(World, deleted_at, seq)], or [] when unavailable."""
        installs = {world.install for world in (*self.worlds, *self.web_worlds)} | {str(self.preparation.root)}
        try:
            return self.engine.deleted_worlds(installs)
        except HOST_ERRORS:
            return []

    def world_access(self, world):
        """Its password and player limit (world_access.Access). Raises ValueError when unreadable."""
        return self.engine.access.get(world.key)

    def set_world_access(self, world, access):
        """Keep a new password / player limit for ``world``; it applies from its next start."""
        self.engine.access.set(world.key, access)
        self.engine._protection = None   # Crash protection is read again at the next check
        self.notify_changed()

    def play_style(self, world):
        """(pve, gamma, damage) the world runs with at its next start, or None when unknown.

        A local world's choice in Connect wins; otherwise the world's own GameUserSettings.ini."""
        from .world_access import read_play
        from .world_config import world_settings_text
        current = read_play(world_settings_text(world))
        if world.studio:
            return current
        try:
            access = self.world_access(world)
        except ValueError:
            return current
        chosen = (access.pve, access.gamma, access.damage)
        if current is None and None in chosen:
            return None
        return tuple(mine if mine is not None else found for mine, found in zip(chosen, current or chosen))

    def web_max_players(self, world):
        """A web world's player limit as Game Studio set it (its own GameUserSettings.ini), or None."""
        from .world_access import ini_max_players
        from .world_config import world_settings_text
        return ini_max_players(world_settings_text(world))

    def world_facts(self, world):
        """What the Details dialog shows about a world's files: {"created", "saved" (epoch seconds or
        None), "size" (bytes or None), "backups" (count)}."""
        facts = {"created": None, "saved": None, "size": None, "backups": len(self.snapshots(world.key))}
        directory = world.directory
        try:
            info = directory.stat()
            facts["created"] = getattr(info, "st_birthtime", info.st_ctime)
            size, saved = 0, None
            for path in directory.rglob("*"):
                if path.is_file():
                    stat = path.stat()
                    size += stat.st_size
                    if path.suffix.casefold() == ".ark":
                        saved = max(saved or 0, stat.st_mtime)
            facts["size"], facts["saved"] = size, saved
        except OSError:
            pass
        return facts

    def running_with_password(self):
        """True/False for the world running now (its run keeps what it started with); None when none."""
        run = self.engine.run
        return None if run is None else run.server_key is not None

    def web_deleted(self, world):
        """True for a world from sharever.app that was deleted there; its saves stay here."""
        import uuid as _uuid
        return bool(world.studio) and self.engine.web_deleted(str(_uuid.UUID(hex=world.key)))

    def world_mods(self, world):
        """[(id, name or None)] for a web world's prepared mods, in load order."""
        if not world.studio:
            return []
        import uuid as _uuid
        from .ark_studio import mod_name, world_mods
        return [(number, mod_name(world.install, number))
                for number in world_mods(world.install, str(_uuid.UUID(hex=world.key)))]

    def restore_deleted(self, world):
        """Bring back a deleted world (a World from deleted_worlds) as a hosting job."""
        if self.active() is not False:
            return False
        return self.submit(lambda: self.engine.restore_deleted(world.install, world.key), action=True)

    def purge_deleted(self, world):
        """Delete a deleted world's backups from this PC for good, as a hosting job."""
        if self.active() is not False:
            return False
        return self.submit(lambda: self.engine.purge_deleted(world.install, world.key), action=True)

    def close(self):
        self.closed = True
        self.timer.stop()
        for reader in (self.crew_reader, self.assistant_reader):
            if reader is not None:
                reader.shutdown(wait=False, cancel_futures=True)
        self.worker.shutdown(wait=True, cancel_futures=True)
        if self.network is not None:
            self.network.close()


CREW_UNLINKED = "Sign in to Sharever again to see your friends’ worlds."


def crew_error_code(error):
    """(code, HTTP status) of a failed network/joinable call: BackendError's code, else "bad_answer"."""
    code = getattr(error, "code", None)
    status = getattr(error, "status", None)
    if isinstance(code, str) and code:
        return code, status if type(status) is int else None
    if isinstance(error, (ValueError, TypeError, AttributeError, KeyError)):
        return "bad_answer", None
    return "unknown", None


def crew_error_message(code, status=None):
    """What the Friends' worlds list says when it couldn't load."""
    if code == "unauthorized":
        return CREW_UNLINKED
    if code == "forbidden":
        return "Sharever didn’t let this PC see your friends’ worlds. Sign in again."
    if code == "network":
        return "Couldn’t reach Sharever. Check your internet connection. Connect tries again."
    if code == "rate_limited":
        return "Sharever is busy right now. Connect tries again in a moment."
    if code in ("bad_answer", "invalid_request", "not_supported"):
        return "Couldn’t read the friends’ worlds list from Sharever. Connect tries again. Updating Connect may help."
    suffix = f" (error {status})" if status else ""
    return f"Sharever couldn’t list your friends’ worlds right now{suffix}. Connect tries again."


def crew_worlds(items):
    """Validated crew worlds from network/joinable: [{worldId, name, hostName, running, ports, map}], at most 32.

    ``ports`` is (game, query) or None; ``hostDeviceId`` is kept for the join. Malformed entries are dropped.
    A world listed twice (old and new host around a handover) shows once: the running entry wins, else the
    first. Only True or "true" counts as running.
    """
    worlds = []
    seen = {}
    for item in items if isinstance(items, (list, tuple)) else ():
        if not isinstance(item, dict):
            continue
        try:
            world = str(uuid.UUID(str(item.get("worldId"))))
        except ValueError:
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        raw = item.get("ports")
        if isinstance(raw, dict):
            raw = (raw.get("game"), raw.get("query"))
        ports = None
        if isinstance(raw, (list, tuple)) and len(raw) >= 2 and all(type(port) is int and 1 <= port <= 65535
                                                                    for port in raw):
            ports = (raw[0], raw[-1])
        host = item.get("hostName")
        device = item.get("hostDeviceId")
        map_name = item.get("map") or item.get("mapId")
        running = item.get("running")
        entry = {"worldId": world, "name": name.strip()[:60],
                 "hostName": host.strip()[:40] if isinstance(host, str) else "",
                 "hostDeviceId": device if isinstance(device, str) and len(device) <= 64 else None,
                 "running": running is True or (isinstance(running, str) and running.lower() == "true"),
                 "ports": ports, "map": map_name if map_name in MAPS else ""}
        if world in seen:
            if entry["running"] and not worlds[seen[world]]["running"]:
                worlds[seen[world]] = entry
            continue
        seen[world] = len(worlds)
        worlds.append(entry)
        if len(worlds) == 32:
            break
    return worlds


def hosting_panel(jobs, parent):
    panel, layout = surface()
    layout.addWidget(label("Local worlds", "section"))
    state = label("Checking local worlds…", "row-title")
    detail = label("", "muted", wrap=True)
    problem = label("", "error", wrap=True)
    web_notice = label("", "muted", wrap=True)
    web_progress = QProgressBar()
    web_progress.setAccessibleName("Sharever web command progress")
    join_notice = label("", "muted", wrap=True)
    join_details = label("", "small", wrap=True)
    layout.addWidget(state)
    layout.addWidget(detail)
    layout.addWidget(problem)
    layout.addWidget(web_notice)
    layout.addWidget(web_progress)
    layout.addWidget(join_notice)
    layout.addWidget(join_details)
    problem.hide()
    web_notice.hide()
    web_progress.hide()
    join_notice.hide()
    join_details.hide()

    choices = QHBoxLayout()
    worlds = QComboBox()
    worlds.setAccessibleName("Local world")
    worlds.addItem("New local world", None)
    maps = QComboBox()
    maps.setAccessibleName("World map")
    choices.addWidget(worlds, 1)
    choices.addWidget(maps, 1)
    layout.addLayout(choices)
    sharing = Toggle("Allow Steam Family Sharing for this world")
    sharing_title = label("Allow Steam Family Sharing", "small", wrap=True)
    sharing_title.setBuddy(sharing)
    sharing_row = QHBoxLayout()
    sharing_row.addWidget(sharing_title, 1)
    sharing_row.addWidget(sharing)
    layout.addLayout(sharing_row)
    sharing_selection = object()

    controls = QHBoxLayout()
    layout.addLayout(controls)

    def refresh():
        nonlocal sharing_selection
        current = jobs.web_progress
        message = ((current.stage + (f" · {current.detail}" if current.detail else "")) if current
                   else jobs.web_notice)
        web_notice.setText(message)
        web_notice.setVisible(bool(message))
        web_progress.setVisible(current is not None)
        if current and current.total:
            web_progress.setRange(0, 1000)
            web_progress.setValue(max(0, min(1000, 1000 * (current.done or 0) // current.total)))
            web_progress.setFormat("%p%")
        else:
            web_progress.setRange(0, 0)
        evidence = jobs.evidence
        root = jobs.preparation.root
        available = (root / RECEIPT).is_file()
        if tuple(worlds.itemData(index) for index in range(1, worlds.count())) != tuple(world.key for world in jobs.worlds):
            selection = worlds.currentData()
            worlds.blockSignals(True)
            worlds.clear()
            worlds.addItem("New local world", None)
            for world in jobs.worlds:
                worlds.addItem(world.title, world.key)
            worlds.setCurrentIndex(max(0, worlds.findData(evidence.world or selection)))
            worlds.blockSignals(False)
        if evidence.world is not None and worlds.currentData() != evidence.world:
            worlds.blockSignals(True)
            worlds.setCurrentIndex(max(0, worlds.findData(evidence.world)))
            worlds.blockSignals(False)
        if not jobs.pending:
            available_maps = jobs.engine.available_maps(root) if available else ()
            if tuple(maps.itemData(index) for index in range(maps.count())) != available_maps:
                selected = maps.currentData()
                maps.clear()
                for key in available_maps:
                    maps.addItem(MAPS[key][0], key)
                maps.setCurrentIndex(max(0, maps.findData(selected)))
        selected_world = worlds.currentData()
        active = jobs.active()
        if selected_world != sharing_selection:
            sharing_selection = selected_world
            current = next((world for world in jobs.worlds if world.key == selected_world), None)
            sharing.setChecked(current.allow_steam_family_sharing if current else jobs.preparation.allow_steam_family_sharing)
        maps.setVisible(selected_world is None)
        choices_visible = active is False
        worlds.setVisible(choices_visible)
        maps.setVisible(choices_visible and selected_world is None and available)
        worlds.setEnabled(not jobs.preparation.busy and not jobs.busy)
        maps.setEnabled(not jobs.preparation.busy and not jobs.busy)
        for control in (sharing, sharing_title):
            control.setVisible(choices_visible and (available or selected_world is not None))
        sharing.setEnabled(not jobs.preparation.busy and not jobs.busy)
        start.setVisible(choices_visible and (available or selected_world is not None))
        start.setEnabled(not jobs.busy and not jobs.preparation.busy and (selected_world is not None or maps.count() > 0))
        can_control = evidence.process_running is True and evidence.phase in (Phase.READY, Phase.PLAYING, Phase.ATTENTION)
        for control in (save, stop):
            control.setVisible(can_control)
            control.setEnabled(not jobs.busy)
        emergency.setVisible(evidence.process_running is True and evidence.phase is Phase.ATTENTION)
        emergency.setEnabled(not jobs.busy)
        can_join = evidence.join_target is not None
        join.setVisible(can_join)
        join.setEnabled(not jobs.busy and not jobs.joining)
        cancel_join.setVisible(jobs.joining)
        target = evidence.join_target or jobs.join_target
        join_details_toggle.setVisible(target is not None)
        details_visible = target is not None and join_details_toggle.isChecked()
        join_details.setVisible(details_visible)
        if target is not None:
            join_details.setText(target.details)
        stage = jobs.join_stage
        join_notice.setText(stage.text(jobs.join_target) if stage is not None else "")
        join_notice.setVisible(stage is not None)
        state.setText(evidence.phase.label)
        if evidence.message:
            message = evidence.message
        elif evidence.query_verified:
            count = evidence.players
            population = "Checking players…" if count is None else f"{count} {'player' if count == 1 else 'players'}"
            map_title = MAPS[evidence.map][0] if evidence.map in MAPS else evidence.map
            message = f"{map_title} · {population}"
            if evidence.saved_at is not None and time.time() - evidence.saved_at < 20:
                message += " · Save verified"
        elif not available and selected_world is None:
            message = "Prepare ARK SE below to host a local world."
        else:
            message = "Choose a world or start a new one on this PC."
        detail.setText(message)

    def clear_problem():
        problem.hide()

    def start_world():
        key, map_name = worlds.currentData(), maps.currentData()
        if key is None:
            answer = QMessageBox.question(
                parent, "Start a local world?",
                "The world will run on this PC. On first start, Windows may ask to apply its firewall rules.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        clear_problem()
        jobs.start(key, map_name, allow_steam_family_sharing=sharing.isChecked())

    def save_world(stop_after=False):
        clear_problem()
        jobs.save(stop=stop_after)

    def end_world():
        answer = QMessageBox.warning(
            parent, "End the local server?",
            "Recent progress may be lost. Try Save and stop first if the server responds.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            clear_problem()
            jobs.emergency_stop()

    def done(world_list, error, action):
        if error:
            problem.setText(error)
            problem.show()

    start = button("Start", start_world, "primary")
    join = button("Join world", jobs.request_join, "primary")
    join.setToolTip("Opens ARK with its server list already filtered, so you can pick this world")
    cancel_join = button("Stop checking", jobs.cancel_join, "ghost")
    join_details_toggle = button("Connection details", refresh, "ghost")
    join_details_toggle.setCheckable(True)
    save = button("Save", save_world)
    stop = button("Save and stop", lambda: save_world(True))
    emergency = button("End server…", end_world, "ghost")
    for action in (start, join, cancel_join, save, stop, emergency):
        controls.addWidget(action)
    controls.addStretch()
    details_actions = QHBoxLayout()
    details_actions.addWidget(join_details_toggle)
    details_actions.addStretch()
    layout.addLayout(details_actions)
    worlds.currentIndexChanged.connect(refresh)
    jobs.changed.connect(refresh)
    jobs.completed.connect(done)
    jobs.preparation.discovered.connect(lambda *_: refresh())
    jobs.preparation.finished.connect(lambda *_: refresh())
    jobs.preparation.availability_changed.connect(refresh)
    refresh()
    return panel
