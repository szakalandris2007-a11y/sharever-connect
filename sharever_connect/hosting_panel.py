"""A small Worlds panel backed by a serialized local hosting worker."""

import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QMessageBox, QProgressBar

from .ark_client_settings import LAN, preset_filter
from .ark_hosting import ArkHosting, Evidence, HOST_ERRORS, Phase
from .ark_join import (
    JOIN_WAIT, STEAM_LAUNCH, STEAM_WAIT, ClientState, JoinStage, active_steam_account, ark_client_state, check_client,
    steam_running,
)
from .ark_local_protocol import Unanswered
from .ark_worlds import MAPS
from .platform import full_screen_in_front
from . import power, uninstall
from .components import Toggle, button, label
from .game_discovery import discover
from .handover import with_seconds_left
from .local import Event
from .network_link import NetworkLink, guest_port_map, open_ark_port_map
from .pages import surface
from .preparation_io import PrepareCancelled, PrepareError, trouble
from .quick_look import QuickLook, do_soon
from .server_preparation import RECEIPT, install_lock, lock_policy
from .world_saves import SuspectSave, epoch_seconds

log = logging.getLogger("sharever_connect.hosting")
# "Then shut down this PC" waits until the stopped world's final save is packed and a heartbeat with finalSave
# reached sharever.app (contract 2.12), so the crew continues without the "hasn't arrived" choice. At most this
# long; then it shuts down anyway (the mark stays on disk and goes out at the next boot).
FINAL_SAVE_CAP = 10 * 60
STILL_ON_AFTER = 30   # seconds after Windows took the shutdown until Connect says that the PC is still on
COUNTDOWN_LATE = 20   # a countdown that ends this many seconds late: the PC slept meanwhile
FRIEND_STAYS = 120   # seconds a friend's PC still counts as here after it was last connected
SENDING_LAST_SAVE = "Sending the last save to Sharever…"


PLAY_LOOK = 10        # seconds between two looks at how much an open ARK sends to a friend's world
PLAY_RATE = 10        # packets a second that only a player's connection reaches, never a Refresh of ARK's list
STILL_RATE = 3        # packets a second a player who stands still in a quiet world keeps up ...
STILL_LOOKS = 6       # ... for this many looks in a row, which pressing Refresh again and again doesn't
PLAY_LASTS = 60          # s of one session with ARK open: the player is in, whatever Join saw of it
PLAY_GAP = 45            # s without a session before the player counts as gone (a level loads, the link moves)
PLAYED = 300          # packets of a visit that may have been play, even when Connect never saw it as such
VISIT_UNUSED = 600   # seconds a visit may wait for ARK to open before Connect leaves it
WAITING = (JoinStage.IN_GAME, JoinStage.STEAM_STARTING, JoinStage.STILL_LOADING)   # ARK was opened; Connect looks for the player in the world
CLIENT_GONE = 10     # seconds without ARK's process before a join says it closed (its launcher hands over to it)
FRIEND_GONE = 60     # seconds a friend's PC may be out of reach before a late join calls it an error


class HostingJobs(QObject):
    observed = Signal(object)
    completed = Signal(object, str, bool)
    tidied = Signal(object, object)   # (world key, bytes freed) after Clean up old backups
    suspect_found = Signal(object)    # world_saves.SuspectSave: a start refused, its save looks damaged
    released = Signal(object)         # world key: a held copy was cleared ("It's fine, share it")
    went_back = Signal(object, object)   # (world key, the Snapshot gone back to) once Go back to this save is done
    started_back = Signal(object, object)   # the same for a start on this PC that went back to it first
    changed = Signal()
    join_checked = Signal(object, object, object)
    join_observed = Signal(object, bool)
    network_seen = Signal(object)
    names_kept = Signal(object, object)   # ({world key: name} now in this PC's record, its worlds from sharever.app)
    client_seen = Signal(object)
    client_now = Signal(object)   # the ARK game client on this PC, every poll (Join waits while it's open)
    crew_seen = Signal(object, object)
    assistant_seen = Signal(object, object)
    shutdown_pending = Signal(int)       # this PC shuts down in this many seconds (cancel_shutdown stops it)
    shutdown_answered = Signal(bool)     # whether Windows took the shutdown (from a worker)
    shutdown_cancelled = Signal()
    shutdown_skipped = Signal(str)       # stopped by itself, but the PC stays on for the player at it (why)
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
        # Looks at the ARK game on this PC and checks before joining a friend: they never wait for a hosting step
        # (a server download keeps the worker above for an hour). Nothing here uses the engine.
        self.game_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-game")
        self.game_look = None     # the last look's future: a new one starts only when it is done
        self.engine = ArkHosting(paths.state / "ark-local-worlds.json", self.observed.emit)
        self.engine.kept_saves = self._kept_saves
        self.engine.on_put_back = self.started_back.emit
        self.engine.window_shown = lambda: bool(getattr(self._saved_preferences(), "server_window", False))
        if diagnostics is not None:
            self.engine.on_launch = lambda report: diagnostics.record(Event.ARK_LAUNCH, launch=report)
        self.evidence = Evidence(process_running=None)
        self.worlds = ()
        self.web_worlds = ()          # worlds sharever.app runs here (Studio), shown but started from the site
        self._web_snapshot = ()
        self._new_names = {}          # {world key: name} from sharever.app that this PC's record doesn't have yet
        self._naming = None           # the write of them that waits for the hosting worker
        self.site_maps = {}           # {world key: map id} as sharever.app last listed it (shown, never the record's)
        self.busy = False
        self.engine.step_waiting = lambda: self.busy or self.closed   # no planned respawn meanwhile (wild_wipe_host)
        self.start_step = False       # the step under way starts a world that lives only on this PC
        self.ended_start = False      # the step that just ended was one: only its error is that start's
        self.web_notice = ""
        self.web_progress = None
        self.lock_waiting = ""   # "Waiting for … to finish…" while a step waits for the server folder
        self.start_queued = False   # a world's start is behind the step that runs now
        self.start_failure = None  # {"step", "reason", "at", "worldId"}: the last web start step that failed here
        self.pending = 0
        self.closed = False
        self.diagnostics = diagnostics
        self.managed_authorized = managed_authorized
        self.join_id = None
        self.join_target = None
        self.join_again = False   # a Join for the world this PC is already in
        self.join_away = None     # (attempt, until): a join that waits for the drive ARK is on
        self.steam_was_off = False   # Steam wasn't running when this join was checked
        self.join_ports = None    # (port map, ARK can list it), worked out when ARK was open at Join
        self.play_seen = None     # (monotonic time, packets, busy looks in a row, quiet ones) while joining a friend
        self.join_stage = None
        self.join_deadline = 0.0
        self.join_started = None
        self.join_reached = None         # monotonic: the friend's PC was last connected during this join
        self.join_saw_client, self.client_gone_since = False, None
        self.steam_handoff_until = 0.0
        self.join_managed = False
        self.join_preflight = None
        self.guest_saw_client = False
        self.guest_gone_since = None     # monotonic time ARK was first seen closed during the visit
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
        self.shutdown_answered.connect(self._shutdown_answered)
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
        self.full_screen = full_screen_in_front
        self.connect_in_front = lambda: False   # set by the window: its own full screen hides no countdown
        self.still_working = lambda: False      # set by the app: a download or a save still needs this PC
        self.countdown = None            # token of the countdown that runs: an older one's end changes nothing
        self.ark_unsure = False          # the last look at the ARK game failed
        self.friend_seen = None          # monotonic time a friend's PC was last connected to the world here
        uninstall.on_before_removal(self.prepare_removal)
        self.observed.connect(self._receive, Qt.ConnectionType.QueuedConnection)
        self.completed.connect(self._complete, Qt.ConnectionType.QueuedConnection)
        self.names_kept.connect(self._names_kept, Qt.ConnectionType.QueuedConnection)
        looked = getattr(preparation, "discovered", None)   # a look for ARK ended (its drive may be back)
        if hasattr(looked, "connect"):
            looked.connect(self._ark_looked_for, Qt.ConnectionType.QueuedConnection)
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
            self.submit(self._open_records)
            self.timer.start()

    def _kept_saves(self, world_id):
        """The saves of a world this PC keeps outside its server folder, for a folder moved by hand (follow_folder)."""
        from .replication import kept_saves
        return kept_saves(self.state_dir / "handover", world_id)

    def _open_records(self):
        self.engine.restore()
        root = getattr(self.preparation, "root", None)
        if root is None:
            return
        try:
            self.engine.follow_folder(root)   # the server folder was moved by hand meanwhile
        except HOST_ERRORS as error:   # never a reason for an error at the start of Connect: the next start tries again
            log.warning("Worlds couldn't follow the server folder (%s)", type(error).__name__)

    def _located(self):
        """The folders the player pointed at in Settings (Locate…), for every look for the game."""
        return tuple(getattr(self.preparation, "manual", None) or ())

    def follow_folder(self):
        """Another server folder was chosen in Settings: worlds whose folder is in it are known there (a folder moved
        by hand). False when it can't be looked at now; the next start of Connect does it."""
        if self.closed or self.active() is not False:
            return False
        root = self.preparation.root
        return self.submit(lambda: self.engine.follow_folder(root), action=True)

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
                local = self.world_named(key)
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
            self.web_notice = ("This PC was signed out while your world is running. The world keeps running here, "
                               "but friends can’t join through Sharever until you sign in again.")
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
                reply = (None, str(error) if isinstance(error, (PrepareError, Unanswered))
                         else "The server didn’t answer. Try again in a moment.")
            except Exception:
                reply = (None, "The server didn’t answer. Try again in a moment.")
            self.assistant_seen.emit(callback, reply)

        try:
            self.worker.submit(run)
        except RuntimeError:
            return False
        return True

    def players_here(self):
        """Who plays in the world running here: [{"steamId", "name"}], or None while that isn't known. The one list
        for every page (28 Dec: each asked ARK by itself, and two named different players): what ARK answered when the
        world was last looked at, every 2.5 s, and nobody when the number beside it says nobody."""
        seen = self.evidence
        if seen.process_running is not True or seen.players is None:
            return None
        return self.engine.players_here() if seen.players else []

    # Admins in ARK (the People tab)      ----------------------------------------------------------
    def ingame_admins(self, world_id, players, callback):
        """Read who may use ARK's admin commands in this world: callback(rows, problem text or "") on the UI
        thread. False (and no callback) while a start or stop runs."""
        from . import ingame_admins

        return self._access_step(world_id, callback, lambda world: ingame_admins.rows(
            world, players, active_steam_account()))

    def admins_by_hand(self, world_id, players, callback):
        """Who was added to the world's admins on this PC, beside sharever.app's list: as ingame_admins."""
        from . import ingame_admins

        return self._access_step(world_id, callback, lambda world: ingame_admins.by_hand(
            world, players, active_steam_account()))

    def banned_players(self, world_id, callback):
        """Who is banned from this world, from its own list: callback(Steam IDs, problem text or "") on the UI
        thread. False (and no callback) while a start or stop runs."""
        from .world_config import access_lists

        return self._access_step(world_id, callback, lambda world: access_lists(world)["bans"], "ban list")

    # Names from sharever.app ------------------------------------------------------------------------------
    def note_names(self, worlds):
        """sharever.app's list was just read (or it took a new name from here): a world of its that has run on this PC
        goes by the name it has there, on screen at once and in this PC's record as soon as the hosting worker is
        free. What runs keeps running: ARK takes the new name at the world's next start."""
        from .world_truth import shown_map, site_name
        if self.closed:
            return
        names, maps = dict(self._new_names), dict(self.site_maps)
        for world in worlds:
            try:
                key = uuid.UUID(str(world.get("worldId"))).hex
            except (ValueError, AttributeError):
                continue
            maps[key] = shown_map(world, maps.get(key, ""))
            kept, name = self.engine.worlds.get(key), site_name(world)
            if kept is not None and kept.studio and name and name != kept.title:
                names[key] = name
            else:
                names.pop(key, None)
        moved = names != self._new_names or maps != self.site_maps
        self._new_names, self.site_maps = names, maps
        if names and (self._naming is None or self._naming.done()):
            try:
                self._naming = self.worker.submit(self._keep_names)
            except RuntimeError:
                pass
        if moved:
            self.web_worlds = self._by_name(self._web_snapshot)
            self.notify_changed()

    def _keep_names(self):
        """On the hosting worker, between its steps: the newest names of that moment go into this PC's record."""
        names = self._new_names
        try:
            self.engine.take_names(names)
        except (OSError, ValueError, PrepareError) as error:
            log.warning("A world's new name couldn't be kept yet: %s", type(error).__name__)
            return   # shown all the same, and tried again with the next list
        self.names_kept.emit(dict(names), tuple(world for world in self.engine.worlds.values() if world.studio))

    def _names_kept(self, names, worlds):
        self._new_names = {key: name for key, name in self._new_names.items() if names.get(key) != name}
        self._web_snapshot = worlds
        self.web_worlds = self._by_name(worlds)
        self.notify_changed()

    def _by_name(self, worlds):
        names = self._new_names
        return tuple(replace(world, title=names[world.key]) if world.key in names else world for world in worlds) \
            if names else worlds

    def world_named(self, key):
        """The world this PC keeps under ``key`` with its newest name, or None."""
        world = self.engine.worlds.get(key)
        return self._by_name((world,))[0] if world is not None else None

    def note_worlds(self, worlds):
        """sharever.app's list of worlds arrived: remember which ones this account created (admin_sources)."""
        from . import admin_sources
        said = tuple(sorted((str(world.get("worldId")), world.get("role") == "owner") for world in worlds
                            if isinstance(world, dict)))
        if self.closed or not said or said == getattr(self, "_worlds_noted", None):
            return
        self._worlds_noted = said
        hosted = [world.get("worldId") for world in worlds
                  if isinstance(world, dict) and world.get("hostIsThisDevice") is True]

        def run():
            self.engine.note_hosted(hosted)
            try:
                admin_sources.note_owned(self.engine.path.parent, [
                    {"worldId": world_id, "role": "owner" if mine else ""} for world_id, mine in said])
                self.engine.keep_creators()
            except (OSError, ValueError) as error:
                log.warning("Whose worlds these are couldn't be kept: %s", type(error).__name__)

        try:
            self.worker.submit(run)
        except RuntimeError:
            pass

    def set_ingame_admin(self, world_id, ref, on, callback):
        """Give or take one person's admin right in ARK, from the world's next start on."""
        from . import ingame_admins

        return self._access_step(world_id, callback, lambda world: ingame_admins.change(
            world, ref, on, active_steam_account() if ref == ingame_admins.ME else None))

    def own_steam_id(self, callback):
        """callback(the Steam ID signed in to Steam on this PC, or None). For worlds/steam-id only, never shown or
        logged."""
        if self.closed:
            return False

        def run():
            self.assistant_seen.emit(callback, (active_steam_account(),))

        try:
            self.worker.submit(run)
        except RuntimeError:
            return False
        return True

    def admin_now(self, world_id, steam_id, callback):
        """callback(ArkHosting.admin_now, for the account signed in to Steam here when ``steam_id`` is None)."""
        if self.closed:
            return False

        def run():
            try:
                found = self.engine.admin_now(world_id, steam_id or active_steam_account())
            except Exception as error:   # noqa: BLE001 - its text could hold a path: only the kind is logged
                log.warning("Whether you are an admin now couldn't be read: %s", type(error).__name__)
                found = None
            self.assistant_seen.emit(callback, (found,))

        try:
            self.worker.submit(run)
        except RuntimeError:
            return False
        return True

    def confirm_creator(self, world_id, steam_id):
        """This account's Steam account was confirmed on People: in a world it created, that entry is kept on this
        PC (admin_sources). Nothing to do for anyone else's world, or one that isn't here."""
        from . import admin_sources

        def step(world):
            if admin_sources.is_owner(self.engine.path.parent, str(world_id)):
                with install_lock(Path(world.install)):
                    admin_sources.confirm(world, steam_id)

        return self.has_world_here(world_id) and self._access_step(world_id, lambda _result, _problem: None, step)

    def has_world_here(self, world_id):
        """True while this PC has the world and no other PC has taken it over."""
        try:
            world = self.engine.worlds.get(uuid.UUID(str(world_id)).hex)
        except ValueError:
            return False
        return world is not None and not (world.managed_epoch is not None and self.engine._epoch_retired(
            str(uuid.UUID(hex=world.key)), world.managed_epoch))

    def _access_step(self, world_id, callback, step, what="admin list"):
        if self.closed or self.busy:
            return False
        from .ingame_admins import MOVED

        def run():
            try:
                if not self.has_world_here(world_id):
                    raise PrepareError(MOVED)
                with lock_policy(f"the world’s {what}", wait=True, cancel=self._go_on, report=self._lock_wait,
                                 start=lambda: self.start_queued):
                    reply = (step(self.engine.worlds[uuid.UUID(str(world_id)).hex]), "")
            except PrepareError as error:
                reply = (None, str(error))
            except Exception as error:   # noqa: BLE001 - its text could hold a path: only the kind is logged
                log.warning("The world's %s couldn't be read or saved: %s", what, type(error).__name__)
                reply = (None, f"Connect couldn’t read or save this world’s {what}. Try again in a moment.")
            self.lock_waiting = ""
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
        local = self.world_named(key)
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
        if self._friend_connected(status):
            self.friend_seen = time.monotonic()
        before = self.evidence
        self.evidence = self._with_handover(replace(before, **self._network_fields(status)))
        self._follow_remote_join()
        self._note_playing(status)
        # netd's status is read every poll too: the pages hear of it only when it moved.
        seen, self._status_seen = getattr(self, "_status_seen", None), status
        if self._moved(before, self.evidence) or seen != status:
            self.notify_changed()

    def _follow_remote_join(self):
        target = self.join_target
        if target is None or not target.remote or self.join_stage not in (
                *WAITING, JoinStage.OPEN_CONNECTING, JoinStage.IN_OPEN_ARK):
            return
        status = self.network.status
        visit = status.world(self.network.guest_world) if self.network.guest_world else None
        if status.state == "error":
            self.network.leave()
            self._join_status(JoinStage.NETWORK_UNAVAILABLE)
        elif self.join_stage not in WAITING:
            self._follow_open_ark(visit)
        elif visit is not None and self._playing(visit):
            self._join_status(JoinStage.CONNECTED)
        else:
            now = time.monotonic()
            if visit is not None and visit.members_connected:
                self.join_reached = now
            if now < self.join_deadline:
                return
            # The friend's world stays mirrored: ARK may still be loading. A short gap in the link is no error.
            if self.join_reached is not None and now - self.join_reached < FRIEND_GONE:
                self._wait_or_stop()
            else:
                self._join_status(JoinStage.NETWORK_UNAVAILABLE)

    def _join_client(self):
        """What ARK did since Join: "open" (it runs or starts), "closed" (it ran and is gone), "never" (it hasn't
        opened) or None (Windows didn't say)."""
        state = getattr(self, "ark_client", None)
        if state is None:
            return None
        if state is not ClientState.CLOSED:
            self.join_saw_client, self.client_gone_since = True, None
            return "open"
        if not self.join_saw_client:
            return "never"
        if self.client_gone_since is None:
            self.client_gone_since = time.monotonic()
        return "closed" if time.monotonic() - self.client_gone_since >= CLIENT_GONE else "open"

    def _wait_or_stop(self):
        """After JOIN_WAIT: while ARK is open the player may still be loading, so Connect keeps looking."""
        stage = {"open": JoinStage.STILL_LOADING, "closed": JoinStage.GAME_CLOSED,
                 "never": JoinStage.ARK_NOT_OPEN}.get(self._join_client(), JoinStage.JOIN_UNCONFIRMED)
        if stage is not JoinStage.STILL_LOADING:
            self.steam_handoff_until = 0   # Join again opens ARK right away
        if stage is not self.join_stage:
            self._join_status(stage)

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
        a player's connection carries many every second, and some even while they stand still."""
        if visit.game_traffic != "on" or not visit.active_game_sessions:
            self.play_seen = None
            return False
        if visit.game_packets is None:
            return True   # this netd doesn't count them
        now = time.monotonic()
        if self.play_seen is None or visit.game_packets < self.play_seen[1]:
            self.play_seen = (now, visit.game_packets, 0, 0)
            return False
        since, packets, looks, quiet = self.play_seen
        if now - since < PLAY_LOOK:
            return False
        rate = (visit.game_packets - packets) / (now - since)
        looks = looks + 1 if rate >= PLAY_RATE else 0
        quiet = quiet + 1 if rate >= STILL_RATE else 0
        self.play_seen = (now, visit.game_packets, looks, quiet)
        return looks >= 2 or quiet >= STILL_LOOKS

    def _note_playing(self, status):
        """When this PC's ARK was last seen playing in the friend's world. A session that lasts tells it also after
        Connect was opened again; ARK's own list opens short ones."""
        there = self.network.guest_world if self.network is not None else None
        visit = status.world(there) if there else None
        if visit is None or not self.ark_client_open or not visit.active_game_sessions:
            self.session_since = None
            return
        now = time.monotonic()
        if self.session_since is None:
            self.session_since = now
        if self.join_stage is JoinStage.CONNECTED or now - self.session_since >= PLAY_LASTS:
            self.played_at = visit.world, now

    session_since = played_at = None

    @property
    def playing_there(self):
        """The id of the friend's world this PC's ARK plays in now, else "". A gap of PLAY_GAP is no leaving."""
        if self.played_at is None or not self.ark_client_open or self.network is None:
            return ""
        world, at = self.played_at
        return world if world == self.network.guest_world and time.monotonic() - at < PLAY_GAP else ""

    def _may_have_played(self):
        """True when so much went through this visit that "ARK closed before you joined" could be wrong."""
        visit = self.network.status.world(self.network.guest_world) if self.network.guest_world else None
        return visit is not None and (visit.game_packets or 0) >= PLAYED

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

    @property
    def ark_may_be_open(self):
        """For what must never happen under a game: also True when the look failed. None until the first look."""
        if getattr(self, "ark_unsure", False):
            return True
        state = getattr(self, "ark_client", None)
        return None if state is None else state is not ClientState.CLOSED

    @property
    def friend_here(self):
        """A friend's PC is connected to the world here to play, or was a moment ago (ARK still loads for them)."""
        return self.friend_seen is not None and time.monotonic() - self.friend_seen < FRIEND_STAYS

    def _friend_connected(self, status):
        host = getattr(status, "host", None)
        connected = [member for member in host.members if member.state == "connected"] if host is not None else []
        if not connected:
            return False
        seen = getattr(getattr(self.network, "supervisor", None), "peers_seen", None)
        peers = (seen(host.world) or ()) if callable(seen) else ()
        copying = {peer.get("deviceId") for peer in peers if peer.get("purpose") == "sync"}
        return any(member.device_id is None or member.device_id not in copying for member in connected)

    def _client_now(self, state):
        """``state``: None when the look failed."""
        if self.closed:
            return
        self.ark_unsure = state is None
        if state is not ClientState.CLOSED:
            self._keep_pc_on()
        if state is None or state is getattr(self, "ark_client", None):
            return
        self.ark_client = state
        if getattr(self, "join_stage", None) is JoinStage.STEAM_STARTING and state is not ClientState.CLOSED:
            self._join_status(JoinStage.IN_GAME)   # Steam is up and opened ARK: the usual steps from here on
        self.notify_changed()   # Join turns off or back on

    def _client_seen(self, state):
        """While mirroring a friend's world: leave once ARK has closed again."""
        if self.closed or self.network is None or not self.network.guest:
            return
        if state is ClientState.CLOSED:
            now = time.monotonic()
            if self.guest_gone_since is None:
                self.guest_gone_since = now
            if self.guest_saw_client and now >= self.steam_handoff_until:
                if now - self.guest_gone_since < CLIENT_GONE:
                    return   # ARK's launcher hands over to the game, or ARK restarts for a mod: not closed yet
                waiting = self.join_stage in WAITING and not self._may_have_played()
                self.leave_friend()
                if waiting and self.join_stage is JoinStage.CANCELLED:   # nobody pressed Cancel
                    self._join_status(JoinStage.GAME_CLOSED)
            elif not self.guest_saw_client and not self.joining and now - self.guest_since >= VISIT_UNUSED:
                # ARK never opened for this visit (0.4.8: a visit left over held this PC "visiting" and
                # every crew save waited "until you leave the world you're visiting").
                self.leave_friend()
        else:
            self.guest_saw_client, self.guest_gone_since = True, None

    def local_ports(self):
        """UDP ports this PC's own world uses (ARK's defaults while they aren't known yet, also while a step that may
        start it still runs: a friend's world mirrored meanwhile must not take them)."""
        evidence = self.evidence
        if evidence.process_running is not True:
            return {7777, 7778, 27015} if self.busy else set()
        target = evidence.join_target
        if target is not None and not target.remote:
            return set(target.remote_ports)
        if evidence.local_port is not None and evidence.local_query_port is not None:
            return {evidence.local_port, evidence.local_port + 1, evidence.local_query_port}
        return {7777, 7778, 27015}

    def _complete(self, worlds, error, action):
        self.pending -= 1
        if action:
            self.busy = self.start_queued = False
            self.ended_start, self.start_step = self.start_step, False
        web = self._by_name(self._web_snapshot)
        moved = (action or error or not getattr(self, "_completed_once", False) or worlds != self.worlds
                 or web != self.web_worlds)
        self._completed_once = True
        self.worlds = worlds
        self.web_worlds = web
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
        stays_on = self.ark_may_be_open is not False or self._covered()   # said at once: no window over a game
        if not callable(gate) or prefs is None or not prefs.auto_shutdown_pc or stays_on:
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

    def _shutdown_decision(self):
        prefs = self._saved_preferences()
        verified = (self.idle_stopped_at is not None
                    and time.monotonic() - self.idle_stopped_at < 600 + FINAL_SAVE_CAP)
        visiting = self.network is not None and bool(self.network.guest)
        try:
            working = bool(self.busy or self.still_working())
        except Exception:   # noqa: BLE001  can't tell: as if something still ran
            working = True
        return power.after_auto_stop(bool(prefs is not None and prefs.auto_shutdown_pc), stop_verified=verified,
                                     evidence=self.evidence, visiting=visiting,
                                     ark_open=self.ark_may_be_open is not False, full_screen=self._covered(),
                                     working=working)

    def schedule_shutdown(self, seconds=power.DELAY):
        """Count down ``seconds``, then shut this PC down. Refused (False) unless a clean idle auto-stop just
        finished, "Then shut down this PC" is on, and nothing still needs this PC (power.after_auto_stop).
        True when the countdown runs (also when it already did)."""
        verified = self.idle_stopped_at is not None
        decision = self._shutdown_decision()
        self.shutdown_refused = decision.reason
        if not decision.go:
            log.info("No shutdown after the automatic stop: %s", decision.reason)
            if verified and decision.reason.startswith("This PC stays on because"):
                self.idle_stopped_at = None   # not later either, for this stop
                self.shutdown_skipped.emit(decision.reason)
            return False
        if self.power.state == "pending":
            return True
        self.power.start()
        self.countdown, ends = object(), time.monotonic() + seconds
        token = self.countdown
        self.shutdown_pending.emit(int(seconds))
        self._later(seconds, lambda: self._countdown_over(token, ends))
        return True

    def _countdown_over(self, token, ends):
        """0: everything is looked at once more, then Windows is asked. The window goes in any case."""
        if self.closed or self.power.state != "pending" or token is not self.countdown:
            return
        decision = self._shutdown_decision()
        if time.monotonic() - ends > COUNTDOWN_LATE:
            decision = power.Decision(False, "This PC slept during the countdown, so it stays on.")
        self.cancel_shutdown()   # Connect's part ends here
        if not decision.go:
            log.info("No shutdown at the end of the countdown: %s", decision.reason)
            self.shutdown_skipped.emit(decision.reason)
            return
        log.info("Asking Windows to shut down after the automatic stop")
        self.game_worker.submit(lambda: self.shutdown_answered.emit(self.power.ask()))

    def _shutdown_answered(self, ok):
        if self.closed:
            return
        if ok:
            self._later(STILL_ON_AFTER, self._still_on)
        else:
            self.shutdown_skipped.emit("Windows didn’t accept the shutdown, so this PC stays on.")

    def _still_on(self):
        if not self.closed:
            self.shutdown_skipped.emit("Windows didn’t shut down. A program may be asking to save.")

    def _covered(self):
        """Another full-screen program is in front, or Windows doesn't say: nobody would see the countdown."""
        return not self.connect_in_front() and self.full_screen() is not False

    def _keep_pc_on(self):
        """ARK opened after the automatic stop: no shutdown under a game. Every poll looks."""
        counting = getattr(getattr(self, "power", None), "state", "") == "pending"
        if counting or getattr(self, "_final_wait", None) is not None:
            log.info("ARK is open on this PC: the shutdown after the automatic stop is cancelled")
            self.cancel_shutdown()
            self.shutdown_skipped.emit("This PC stays on because ARK is open.")

    def cancel_shutdown(self):
        """End the countdown, or the wait for the final save before it. Windows knows nothing of either."""
        counting = self._final_wait is not None or self.power.state == "pending"
        self._final_wait = None
        self.power.cancel()
        if counting:
            self.idle_stopped_at = None
            self.shutdown_cancelled.emit()
        return True

    def _lock_wait(self, text):
        """Shown while a step waits for the server folder (worker thread: the UI reads it on changed)."""
        if text != getattr(self, "lock_waiting", ""):
            self.lock_waiting = text
            self.notify_changed()

    def _go_on(self):
        """A step that waits for the server folder ends here once Connect closes: nothing of it was begun."""
        if self.closed:
            raise PrepareCancelled("Connect is closing. Nothing was changed.")

    def start_waits(self):
        """A world's start is ready to go, but another step the player asked for still runs. When that one waits for a
        mod download (deleting a world, a backup), the download gives way: for the start, not for that step."""
        if self.busy:
            self.start_queued = True

    def submit(self, operation, *, action=False, start=False):
        """``start``: the step starts a world, or is part of that (a mod download in the background gives way)."""
        if self.closed or self.busy or (self.pending and not action):
            return False
        self.pending += 1
        self.busy = action
        if action:   # a poll (busy stays off) shows nothing new until it is answered
            self.start_queued = bool(start)
            self.notify_changed()

        def run():
            try:
                # A step the player asked for waits for a busy server folder (and says so) instead of failing.
                with lock_policy("a step in Connect", wait=action, cancel=self._go_on,
                                 start=(lambda: start or self.start_queued) if action else False,
                                 report=self._lock_wait if action else None):
                    operation()
            except HOST_ERRORS as error:
                # Preserve raw vendor output, paths, and credentials inside the worker.
                # What went wrong, never a guess at it: a hint at the storage drive stood here for
                # a file in use, a full drive and a fault of Connect's alike. The whole error goes to the log.
                if not isinstance(error, PrepareError):
                    log.warning("A server step failed (%s)", type(error).__name__,
                                exc_info=(type(error), error, error.__traceback__))
                problem = trouble(error, "Connect couldn’t finish that.")
                self.engine.observe()
            except Exception as error:   # noqa: BLE001 - anything else must still end the step, or busy stays on for good
                log.exception("A server step failed unexpectedly")
                problem = trouble(error, "Connect couldn’t finish that.")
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
        attempt = self.join_id if self.join_stage in WAITING and not remote else None
        guest = self.network is not None and self.network.guest
        if self.network is not None:
            self.network.refresh()
            self._follow_remote_join()

        def look():
            try:
                state = ark_client_state()
            except HOST_ERRORS:
                state = None
            self.client_now.emit(state)
            if guest and state is not None:
                self.client_seen.emit(state)

        if not self.closed and (self.game_look is None or self.game_look.done()):
            self.game_look = self.game_worker.submit(look)

        def observe():
            self.engine.observe()
            self.engine.keep_creators_later()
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
        return self.join_stage in (JoinStage.CHECKING, *WAITING, JoinStage.OPEN_CONNECTING)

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
                inventory = discover(manual=self._located())   # also an ARK located by hand in Settings
                problem = check_client(inventory) or self.engine.check_join_target(target)
                if problem is None:
                    client = ark_client_state()
                    if client is ClientState.CLOSED:
                        self.steam_was_off = not steam_running()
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
                inventory = discover(manual=self._located())   # also an ARK located by hand in Settings
                problem = check_client(inventory)
                if problem is None:
                    client = ark_client_state()
                    if client is ClientState.CLOSED:
                        self.steam_was_off = not steam_running()
                        preset_filter(inventory.installations, LAN, self.state_dir)
                    else:
                        # The session this PC already has for the world keeps its ports.
                        kept = self.network.guest_session if again else None
                        self.join_ports = ((kept[2], True) if kept and tuple(kept[1]) == tuple(target.remote_ports)
                                           else open_ark_port_map(target.remote_ports, self.local_ports()))
            except HOST_ERRORS:
                problem = JoinStage.CLIENT_NOT_FOUND
            self.join_checked.emit(attempt, problem, client)

        self.join_preflight = self.game_worker.submit(preflight)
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
            self._join_stopped(problem)
            return
        self.join_managed = self.evidence.studio_mods is not None
        now = time.monotonic()
        if client is ClientState.CLOSED and now >= self.steam_handoff_until:
            if not self._open_steam():
                self._join_status(JoinStage.STEAM_UNAVAILABLE)
                return
            # Don't ask Steam again while it is still starting ARK.
            self.steam_handoff_until = now + 90
        self._begin_wait(now, client)

    def _join_stopped(self, problem):
        """A join its check stopped. With ARK's drive away it goes on by itself when that is back soon."""
        self.join_away = ((self.join_id, time.monotonic() + JOIN_WAIT) if problem is JoinStage.CLIENT_AWAY else None)
        self._join_status(problem)

    def _ark_looked_for(self, _request, inventory):
        waits, target = self.join_away, self.join_target
        if waits is None or inventory is None or self.closed:
            return
        if self.join_stage is not JoinStage.CLIENT_AWAY or waits[0] != self.join_id or time.monotonic() > waits[1]:
            self.join_away = None
            return
        if check_client(inventory) in (JoinStage.CLIENT_AWAY, JoinStage.CLIENT_NOT_FOUND) or target is None:
            return
        self.join_away = None
        log.info("ARK's drive is back: the join goes on (code J12)")
        if target.remote:
            self.request_join_friend(target)
        else:
            self.request_join()

    def _open_steam(self):
        """Ask Windows to open ARK through Steam. False when it can't. With Steam closed, Windows answers only once
        steam.exe has been read from the disk: seconds on a slow PC, and the window doesn't wait for them."""
        attempt = self.join_id

        def late(opened):
            log.info("Windows opened Steam late: %s (code J13)", "yes" if opened else "no")
            if opened or self.closed or attempt != self.join_id or self.join_stage not in WAITING:
                return
            self.steam_handoff_until = 0
            if self.join_target is not None and self.join_target.remote and self.network is not None:
                self.network.leave()
            self._join_status(JoinStage.STEAM_UNAVAILABLE)

        return do_soon(lambda: bool(QDesktopServices.openUrl(QUrl(STEAM_LAUNCH))), late) is not False

    def _begin_wait(self, now, client):
        steam_first = client is ClientState.CLOSED and self.steam_was_off
        self.join_deadline = now + JOIN_WAIT + (STEAM_WAIT if steam_first else 0)
        self.join_saw_client, self.client_gone_since = client not in (None, ClientState.CLOSED), None
        self.join_reached = self.play_seen = None
        if client is not None:
            self.ark_client = client   # the last poll may be older than what the check just saw
        self._join_status(JoinStage.STEAM_STARTING if steam_first else JoinStage.IN_GAME)

    def _checked_remote_join(self, problem, client):
        if problem is not None:
            self._join_stopped(problem)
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
        self.guest_saw_client, self.guest_gone_since = open_ark, None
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
            if not self._open_steam():
                self.network.leave()
                self._join_status(JoinStage.STEAM_UNAVAILABLE)
                return
            self.steam_handoff_until = now + 90
        self._begin_wait(now, client)

    def _observe_join(self, attempt, confirmed):
        if self.closed or attempt != self.join_id or self.join_stage not in WAITING:
            return
        if self.evidence.process_running is False or self.evidence.world != self.join_target.world:
            self._join_status(JoinStage.WORLD_CHANGED)
        elif self.join_managed and not self.managed_authorized():
            self._join_status(JoinStage.NOT_AUTHORIZED)
        elif confirmed:
            self.steam_handoff_until = 0
            self._join_status(JoinStage.JOINED)
        elif self._join_client() == "closed" or time.monotonic() >= self.join_deadline:
            self._wait_or_stop()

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
        self.start_step = self.submit(lambda: self.engine.start(
            root, key, map_name, manual=manual, allow_steam_family_sharing=allow_steam_family_sharing), action=True,
            start=True)
        return self.start_step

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
        first. Refused while a world runs or another step is busy. ``went_back`` says when it is done: replication
        then sends that save to the crew, and the page says so."""
        if self.preparation.busy or self.active() is not False:
            return False
        return self.submit(lambda: self.went_back.emit(world, self.engine.go_back(world, seq)), action=True)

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
        submitted = self.submit(run, action=True)
        self.start_step = submitted and start
        return submitted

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
        try:
            return self.engine.deleted_worlds(self._deleted_roots())
        except HOST_ERRORS:
            return []

    def _installs(self):
        return {world.install for world in (*self.worlds, *self.web_worlds)} | {str(self.preparation.root)}

    def _deleted_roots(self):
        """Where Recently deleted looks: the worlds' folders, the server folder in use, and the ones used before it
        (PreparationJobs.deleted_roots). After "Switch" with no world left in the old folder, the worlds deleted there
        were no longer listed, though their backups were all there. keeps_save_of doesn't look there on purpose: a
        start brings a kept save back only from its own server folder, so a save elsewhere isn't one to start from."""
        roots = getattr(self.preparation, "deleted_roots", None)
        try:
            more = {str(folder) for folder in roots()} if callable(roots) else set()
        except (OSError, TypeError, ValueError):
            more = set()
        return self._installs() | more

    def keeps_save_of(self, world_id):
        """Whether this PC has a save of a sharever.app world to start from (ArkHosting.keeps_save_of)."""
        try:
            return self.engine.keeps_save_of(world_id, self._installs()) is not False
        except (*HOST_ERRORS, ValueError):
            return False

    def world_access(self, world):
        """Its password and player limit (world_access.Access). Raises ValueError when unreadable."""
        return self.engine.access.get(world.key)

    def set_world_access(self, world, access):
        """Keep a new password / player limit for ``world``; it applies from its next start."""
        if world.studio:   # sharever.app hears of a password that was added or removed once the world runs with it
            try:
                before = self.engine.access.get(world.key)
                unsent = before.password_unsent or before.protected != access.protected
            except ValueError:
                unsent = True
            access = replace(access, password_unsent=unsent)
        self.engine.access.set(world.key, access)
        self.engine._protection = None   # Crash protection is read again at the next check
        self.notify_changed()

    def respawn_plan(self, world):
        """The world's planned respawns (wild_wipe_host.Plan). File work: not on the UI thread."""
        return self.engine.respawns.plan(world.key)

    def choose_respawn(self, world, *, hours=None, once=None):
        """Keep the owner's choice, also for the world running now. File work: not on the UI thread."""
        plan = self.engine.respawns.choose(world.key, hours=hours, once=once)
        self._respawn_answer()
        return plan

    def ask_respawn(self, what, view):
        """"skip" or "later" for the respawn ``view`` (evidence.respawn) shows. Never refused."""
        self.engine.respawns.ask(what, view)
        self._respawn_answer()

    def _respawn_answer(self):
        if not self.closed:
            try:
                self.worker.submit(self.engine.respawns.answer)
            except RuntimeError:   # closing
                pass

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
        None), "size" (bytes or None), "backups" (count)}, and "back" (when that save was made, as in its manifest)
        while the world is at a save it was put back to. Every file of the world is looked at: on a slow or sleeping
        drive the window gets the facts from before, and hears of the new ones by ``changed``."""
        if getattr(self, "looks", None) is None:
            self.looks = QuickLook(self)
            self.looks.late.connect(lambda _key: self.notify_changed())
        found = self.looks.ask(("facts", world.key), lambda: self._world_facts(world))
        return dict(found) if found is not None else {"created": None, "saved": None, "size": None, "backups": 0}

    def _world_facts(self, world):
        kept = self.snapshots(world.key)
        facts = {"created": None, "saved": None, "size": None, "backups": len(kept)}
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
            newest = max(kept, key=lambda item: item.seq, default=None)
            back = getattr(newest, "back_to", None)
            if back is not None and saved and saved <= epoch_seconds(newest.created_at):   # nothing saved since
                facts["saved"], facts["back"] = epoch_seconds(back[1]), back[1]   # not "Saved 02:04" for the save of 02:00
        except (OSError, ValueError, AttributeError, TypeError):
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
        from .workshop_search import shown_title
        return [(number, shown_title(number, mod_name(world.install, number)))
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
        for worker in (self.game_worker, self.worker):   # what still runs ends first: no thread outlives Connect
            worker.shutdown(wait=True, cancel_futures=True)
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
        return "Sharever is busy. Connect tries again in a moment."
    if code in ("bad_answer", "invalid_request", "not_supported"):
        return "Couldn’t read your friends’ worlds. Connect tries again. Updating Connect may help."
    suffix = f" (error {status})" if status else ""
    return f"Couldn’t read your friends’ worlds right now{suffix}. Connect tries again."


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
        started_as = item.get("runningName")   # 0.5.4, optional: the name it was started under
        if isinstance(started_as, str) and started_as.strip() and len(started_as) <= 80:
            entry["runningName"] = started_as.strip()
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
