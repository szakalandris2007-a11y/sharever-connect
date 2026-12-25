"""Carries out wild_wipe's decisions for the world running here, and keeps each world's choice (0.5.4).

RespawnKeeper lives on the engine's own thread (ark_hosting.ArkHosting): one tick after each good look at the
server, never while it saves, starts or stops. Nothing here raises into the engine. Only ``plan``, ``choose``,
``ask`` and ``by_hand`` may be called from another thread.

The choice (RespawnStore) is a small file of its own next to the world passwords' (world_access.FILE_NAME), not in
it: the remaining time is written every few minutes while a world runs, and a power cut in the middle of one of
those writes must never cost the passwords. It holds no secret. It moves with the world as Crash protection does.

The order around a respawn, so that a crash anywhere never makes it come twice:
1. a confirmed save and its copy (skipped only right after the start, with nobody in since),
2. who is online now, and what the player pressed meanwhile,
3. on disk: the full interval again, and "sent" for the one-time respawn. If this can't be written, nothing is sent,
4. the command,
5. on disk: "off" for the one-time respawn once ARK confirmed it.
Connect or the PC gone between 3 and 5: the one-time respawn stays "sent". It never starts by itself again; the
switch reads off and says that it wasn't confirmed.
"""

import logging
import time
from collections import deque
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from threading import Lock

from . import wild_wipe
from .ark_local_protocol import AdminAction, AdminCommand, LocalOperation, NoReply
from .wild_wipe import FAILED, OK, UNKNOWN, View, WildRespawn, clean_hours, clean_left

log = logging.getLogger("sharever_connect.wild_wipe")

FILE_NAME = "wild-respawn.json"
KEEP_EVERY = 5 * 60            # seconds of running time between two writes of the remaining time
WORLD_LIMIT = 100              # far below what read_record takes in one file (64 KB)
PACKAGE_KEY = "wildRespawn"    # beside "play" in a world's package (world_handoff), older versions ignore it
WAITING, SENT, NO = "waiting", "sent", "off"


@dataclass(frozen=True)
class Plan:
    """One world's choice. ``once``: "waiting" for a start, "sent" (never confirmed, see above) or "off".
    ``once_run``: the run it was switched on in; it waits for a later one. ``*_at``: when the owner chose it
    (epoch seconds), so the newest choice wins when a world comes back from another PC."""
    hours: int = 0
    left: float | None = None
    once: str = NO
    once_run: str = ""
    hours_at: float = 0.0
    once_at: float = 0.0
    wait: float = 0.0        # "1 hour later" for the one-time respawn, still to go in the run ``wait_run``
    wait_run: str = ""


def _when(value):
    return float(value) if type(value) in (int, float) and 0 <= value < 1e12 else 0.0


def _read_plan(item):
    if not isinstance(item, dict):
        return Plan()
    def run(name):
        value = item.get(name)
        return value if isinstance(value, str) and len(value) <= 64 else ""

    hours, once = clean_hours(item.get("hours")), item.get("once")
    return Plan(hours, clean_left(item.get("left"), hours), once if once in (WAITING, SENT) else NO, run("once_run"),
                _when(item.get("hours_at")), _when(item.get("once_at")),
                min(_when(item.get("wait")), float(wild_wipe.MAX_LEFT)), run("wait_run"))


class RespawnStore:
    """{world key: Plan} in one JSON file. Every change reads, changes and writes under one lock, and touches only
    its own fields: a dialog open for minutes never brings an old value back. An unreadable file reads as "off"
    for every world: when unsure, nothing respawns. A file that only can't be opened right now (a virus scanner
    holds it) is never written over: the other worlds' choices in it are still good."""

    def __init__(self, path):
        self.path, self.lock, self._told = Path(path), Lock(), False

    def _load(self, writing=False):
        from .ark_worlds import read_record
        try:
            document = read_record(self.path, {})
            worlds = document.get("worlds", {}) if document.get("version", 1) == 1 else {}
            return {key: _read_plan(item) for key, item in worlds.items() if isinstance(key, str)}
        except Exception as error:   # noqa: BLE001  unreadable in any way: off
            if writing and isinstance(error, OSError):
                raise
            if not self._told:
                self._told = True
                log.warning("The respawn settings couldn't be read (%s): off until they are set again",
                            type(error).__name__)
            return {}

    def get(self, key):
        with self.lock:
            return self._load().get(key, Plan())

    def change(self, key, change):
        """Store ``change(plan)`` and return it. Raises OSError or ValueError when it can't be written."""
        from .ark_worlds import write_record
        with self.lock:
            worlds = self._load(writing=True)
            before = worlds.get(key, Plan())
            after = change(before)
            if after != before:
                worlds[key] = after
                if len(worlds) > WORLD_LIMIT:
                    oldest = min((k for k in worlds if k != key),
                                 key=lambda k: max(worlds[k].hours_at, worlds[k].once_at))
                    del worlds[oldest]
                write_record(self.path, {"version": 1, "worlds": {k: asdict(plan) for k, plan in worlds.items()}})
            return after


def travelling(plan):
    """What moves with the world in its package. Always there, so a package without it is an older Connect's."""
    return {"hours": plan.hours, "left": None if plan.left is None else int(plan.left),
            "once": plan.once == WAITING, "hoursAt": plan.hours_at, "onceAt": plan.once_at}


def clean_travelling(value, now=None):
    """A package's respawn part, or None for a missing or odd one (the package itself is never refused for it)."""
    now = time.time() if now is None else now
    if not isinstance(value, dict) or not {"hours", "left", "once", "hoursAt", "onceAt"} <= value.keys():
        return None
    hours, left, once = value["hours"], value["left"], value["once"]
    if type(hours) is not int or hours not in wild_wipe.HOURS or type(once) is not bool or any(
            type(value[key]) not in (int, float) or not 0 <= value[key] <= now + 86400 for key in ("hoursAt", "onceAt")):
        return None
    return {"hours": hours, "left": clean_left(left, hours), "once": once,
            "hoursAt": float(value["hoursAt"]), "onceAt": float(value["onceAt"])}


def arrived(mine, value):
    """This PC's Plan for a world that arrives with ``value``. For each of the two settings the newer choice wins.
    From an older Connect (None) the interval stays as it was here, but a waiting one-time respawn is dropped: it
    may have happened on a PC in between. The same choice that is done on one side is done."""
    value = clean_travelling(value)
    if value is None:
        return replace(mine, left=clean_left(None, mine.hours), once=NO, once_run="")
    hours, hours_at, left = mine.hours, mine.hours_at, clean_left(None, mine.hours)
    if value["hoursAt"] >= mine.hours_at:
        hours, hours_at, left = value["hours"], value["hoursAt"], value["left"]
    once, once_at = mine.once, mine.once_at
    if value["onceAt"] > mine.once_at or value["onceAt"] == mine.once_at and not value["once"]:
        once, once_at = WAITING if value["once"] else NO, value["onceAt"]
    return Plan(hours, left, once, "", hours_at, once_at)


class _ChoiceChanged(Exception):
    pass


class RespawnKeeper:
    def __init__(self, host, path):
        self.host = host
        self.store = RespawnStore(path)
        self.asked = deque()         # what the player pressed, taken up on the engine's thread
        self._fresh = None           # the run seen going from loading to ready by this Connect
        self._forget()

    def _forget(self):
        self.nonce, self.schedule, self.plan_now, self.ready_at = None, None, Plan(), None
        self.wiped_at, self._kept, self._told = None, None, set()
        self._sent = self._unkept = False   # the command went out; something couldn't be written yet

    # Any thread ----------------------------------------------------------------------------------------------
    def plan(self, key):
        return self.store.get(key)

    def choose(self, key, *, hours=None, once=None):
        """Keep the owner's choice (file work: not on the UI thread). A one-time respawn chosen while the world is
        up waits for its next start. Raises OSError or ValueError when it can't be kept."""
        run = self.host.run
        up = run.nonce if run is not None and run.world == key and run.ready is not False else ""

        def change(plan):
            now = time.time()
            if hours is not None and clean_hours(hours) != plan.hours:
                plan = replace(plan, hours=clean_hours(hours), left=clean_left(None, clean_hours(hours)), hours_at=now)
            if once is not None and (once is True) != (plan.once == WAITING):
                plan = replace(plan, once=WAITING if once else NO, once_run=up if once else "", once_at=now)
            elif once is False and plan.once == SENT:
                plan = replace(plan, once=NO, once_at=now)
            return plan

        plan = self.store.change(key, change)
        self.asked.append(("plan", key))
        return plan

    def ask(self, what, view):
        """"skip" or "later" for the respawn ``view`` showed. Taken up at once when the engine is free, else as soon
        as its step ends and in any case right before the command goes out."""
        if what in ("skip", "later") and isinstance(view, View):
            self.asked.append((what, (view.run, view.turn if what == "skip" else view.step)))

    # The engine's thread ---------------------------------------------------------------------------------------
    def loaded(self, run):
        """``run`` answered for the first time and this Connect saw it load: nobody has played in it yet."""
        self._fresh = run.nonce

    def answer(self):
        """Take up what was pressed now, without waiting for the next tick."""
        try:
            run = self.host.run
            if run is None or run.nonce != self.nonce:
                return              # nothing planned yet: the first tick takes it up
            now = time.monotonic()
            if self._take(run, now):
                self._keep(run, force=True)
            self._publish(run, now)
        except Exception as error:  # noqa: BLE001  a button never harms the hosting thread
            self._oddly(error)

    def tick(self, run, world, players):
        """After each good look at the running world. ``players``: online now, None when unknown."""
        try:
            host = self.host
            if host.run is None or host.run.nonce != run.nonce or host.run.exit_requested:
                return
            self._sent = False
            self._tick(host.run, host.worlds.get(world.key, world), players)
        except Exception as error:  # noqa: BLE001  never into observe(): saving and stopping go on as always
            self._oddly(error)
            if self.schedule is not None and self.schedule.acting is not None:
                self.schedule.done(self.schedule.acting, UNKNOWN if self._sent else FAILED, time.monotonic(), "save")

    def by_hand(self, nonce):
        """The player wiped the wild creatures of the run ``nonce`` (server_commands): the count starts again, also
        when ARK gave no answer, since it may have worked. Taken up at the next tick, whatever thread this is."""
        self.asked.append(("hand", (nonce, time.time())))

    def shown(self, run, phase):
        """The View for this evidence, or None: nothing planned, or the world isn't up. Never raises."""
        try:
            return self._view(run, phase)
        except Exception as error:  # noqa: BLE001
            self._oddly(error)
            return None

    def _view(self, run, phase):
        if (run is None or self.schedule is None or run.nonce != self.nonce
                or getattr(phase, "name", "") not in ("READY", "PLAYING", "SAVING")):
            return None
        view = self.schedule.view(time.monotonic())
        waits = self.plan_now.once == WAITING and not self.schedule.once
        if view.phase == "off" and not waits:
            return None
        return replace(view, once_next=waits, wiped_at=self.wiped_at, run=run.nonce)

    # Handover --------------------------------------------------------------------------------------------------
    def travelling(self, key):
        return {PACKAGE_KEY: travelling(self.store.get(key))}

    def arrived(self, key, play):
        """The world came here in a package whose settings are ``play``."""
        try:
            value = play.get(PACKAGE_KEY) if isinstance(play, dict) else None
            self.store.change(key, lambda mine: arrived(mine, value))
        except Exception as error:  # noqa: BLE001  a handover never fails for this
            self._oddly(error)

    # Inside ----------------------------------------------------------------------------------------------------
    def _oddly(self, error):
        """Something unexpected: noted once per kind and run, never raised."""
        kind = type(error).__name__
        if kind not in self._told:
            self._told.add(kind)
            log.warning("The planned respawn hit a problem (%s): hosting goes on as always", kind)

    def _armed(self, run):
        plan = self.plan_now
        return plan.once == WAITING and plan.once_run != run.nonce

    def _load(self, run, now):
        if self.nonce == run.nonce:
            return
        self._forget()
        self.plan_now = plan = self.store.get(run.world)
        self.nonce, self.ready_at = run.nonce, now
        self.schedule = WildRespawn(plan.hours, plan.left, self._armed(run), fresh=self._fresh == run.nonce)
        if plan.wait_run == run.nonce:
            self.schedule.once_left = plan.wait          # Connect restarted, the world ran on
        self._kept = self.schedule.left
        if plan.hours or self.schedule.once:
            log.info("Planned respawn: every %d h, %s min left%s", plan.hours,
                     "-" if plan.left is None else round(plan.left / 60), ", once after this start"
                     if self.schedule.once else "")

    def _take(self, run, now):
        """Everything pressed since the last look. True when something changed."""
        changed = False
        while self.asked:
            what, about = self.asked.popleft()
            if what == "plan":
                if about == run.world:
                    if self._unkept:   # first what happened here: an old "waiting" on disk must not come back
                        self._keep(run, force=True)
                    self.plan_now = self.store.get(run.world)
                    self.schedule.set_hours(self.plan_now.hours, now)
                    self.schedule.set_once(self._armed(run), now)
                    changed = True
            elif about[0] != run.nonce:
                continue             # pressed for a run that is over
            elif what == "hand":
                self.schedule.wiped_by_hand(now)
                self.wiped_at, changed = about[1], True
            elif what == "skip":
                changed = self.schedule.skip(now, about[1]) or changed
            else:
                changed = self.schedule.later(now, step=about[1]) or changed
        if changed:
            log.info("Planned respawn: changed on this PC")
        return changed

    def _keep(self, run, force=False):
        """Write what must outlive this run: the remaining time, and the end of the one-time respawn."""
        left, once = self.schedule.left, self.schedule.once
        if not (force or self._unkept) and (
                left is None or self._kept is not None and abs(self._kept - left) < KEEP_EVERY):
            return
        self._kept, self._unkept = left, True
        known = self.plan_now

        def change(plan):
            if plan.hours == self.schedule.hours:
                plan = replace(plan, left=left)
            if known.once == WAITING and plan.once == WAITING and plan.once_at == known.once_at \
                    and self._armed(run) and not once:
                plan = replace(plan, once=NO, once_run="")   # done or skipped; a newer choice stays
            wait = self.schedule.once_left if once else 0.0
            return replace(plan, wait=wait, wait_run=run.nonce if wait else "")

        try:
            self.plan_now = self.store.change(run.world, change)
            self._unkept = False
        except Exception as error:  # noqa: BLE001  tried again at the next tick; until then the older time stays
            self._oddly(error)

    def _publish(self, run, now):
        """Tell the pages when what they show changed; the time running down is no change."""
        host = self.host
        view = self.shown(run, host.evidence.phase)
        if host.evidence.world == run.world and host.evidence.respawn != view and \
                host.evidence.phase.name in ("READY", "PLAYING"):
            host.evidence = replace(host.evidence, respawn=view)
            host.publish(host.evidence)

    def _busy(self):
        try:
            return bool(self.host.step_waiting())
        except Exception:   # noqa: BLE001  unsure: busy
            return True

    def _tick(self, run, world, players):
        now = time.monotonic()
        self._load(run, now)
        changed = self._take(run, now)
        action = self.schedule.tick(now, self.ready_at, players, self._busy())
        if action is not None:
            changed = True
            if action.kind == "say":
                self._say(run, world, action)
            else:
                self._wipe(run, world, action)
        self._keep(run, force=changed)
        self._publish(run, time.monotonic())

    def _say(self, run, world, action):
        try:
            self.host._command(run, world, AdminCommand(AdminAction.BROADCAST, action.text))
            result = OK
        except Exception as error:  # noqa: BLE001  any failure: not confirmed
            result = self._how(error)
        log.info("Planned respawn: %s %s", f"the {action.minutes} min warning" if action.minutes else "the notice",
                 {OK: "went out", FAILED: "didn't go out", UNKNOWN: "wasn't confirmed"}[result])
        self.schedule.done(action, result, time.monotonic())

    @staticmethod
    def _how(error):
        """FAILED only when the command certainly never went out: refused before the connection, or no connection.
        Anything else may have been carried out."""
        import psutil

        from .device_store import CredentialStorageError
        from .preparation_io import PrepareError
        before = isinstance(error, (PrepareError, CredentialStorageError, psutil.Error, ConnectionRefusedError))
        return FAILED if before or isinstance(error, TimeoutError) and not isinstance(error, NoReply) else UNKNOWN

    def _wipe(self, run, world, action):
        host, schedule = self.host, self.schedule
        if action.save:
            why = "save"
            try:
                run, stamp = host._save(run, world)
                why = "" if host._snapshot(host.worlds.get(world.key, world), "automatic", stamp) else "copy"
            except Exception as error:  # noqa: BLE001  not confirmed, whatever it was: no respawn
                log.warning("Planned respawn: the save before it failed (%s)", type(error).__name__)
            if why:
                schedule.done(action, FAILED, time.monotonic(), why)
                return
        try:
            players = host._command(run, world, LocalOperation.PLAYERS, refresh_firewall=False)
            players = int(players) if isinstance(players, int) else None
        except Exception:   # noqa: BLE001  unknown counts as somebody
            players = None
        now = time.monotonic()
        self._take(run, now)
        if host._superseded(run.studio_scope):
            schedule.hold()          # the world moved to another PC: this copy stops at the next look
            return
        if players is None and schedule.count is None:
            # Nobody was online a moment ago and now ARK doesn't say: not at the next look again, with one more save
            schedule.done(action, FAILED, now, "answer")
            return
        if not schedule.go(now, players, self._busy()):
            return
        once = schedule.once
        try:
            self._spend(run)
        except _ChoiceChanged:       # in this very moment: the next tick goes by what is on disk now
            self.asked.append(("plan", run.world))
            schedule.hold()
            return
        except Exception as error:  # noqa: BLE001
            log.warning("Planned respawn: it couldn't be noted first (%s)", type(error).__name__)
            schedule.done(action, FAILED, time.monotonic(), "disk")
            return
        self._sent = True
        from .server_commands import Outcome, wipe
        result = {Outcome.SILENT: OK, Outcome.NOT_SENT: FAILED}.get(wipe(host, run, world), UNKNOWN)
        log.info("Planned respawn (%s): %s", "once after the start" if once else "every few hours",
                 {OK: "done", FAILED: "the command didn't go out", UNKNOWN: "sent, but ARK didn't confirm it"}[result])
        schedule.done(action, result, time.monotonic(), "answer")
        if result == OK:
            self.wiped_at = time.time()
        if once and result != UNKNOWN:
            self._settle(run, NO if result == OK else WAITING)

    def _spend(self, run):
        """Before the command: on disk it has happened (step 3 above). A choice made in this very moment wins."""
        schedule, known = self.schedule, self.plan_now

        def change(plan):
            # "sent" while it still waits here: the command didn't go out, and that couldn't be written (_settle)
            if plan.hours != schedule.hours or schedule.once and (
                    plan.once not in (WAITING, SENT) or plan.once_at != known.once_at):
                raise _ChoiceChanged
            return replace(plan, left=clean_left(None, plan.hours), once=SENT if schedule.once else plan.once)

        self.plan_now = self.store.change(run.world, change)

    def _settle(self, run, once):
        known = self.plan_now
        try:
            self.plan_now = self.store.change(run.world, lambda plan: replace(plan, once=once) if (
                plan.once == SENT and plan.once_at == known.once_at) else plan)
        except Exception as error:  # noqa: BLE001  it stays "sent": never again by itself
            self._oddly(error)
