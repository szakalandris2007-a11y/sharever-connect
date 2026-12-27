"""Get ready to host: phase 1 of taking over a crew world (0.4.8).

Everything a takeover needs that doesn't need the host role runs here ahead of time, one step after
the other, each shown on the checklist card in Worlds:

    Latest save found · Copied to this PC · Verified · In place · Server files ready · Mods ready ·
    Password ready · This PC can host

When all of them pass, a ready-ticket is written (ready.py) and the world's row says
"Ready to host ✓ · save from 22:14". Start (phase 2) then only claims the host: sharever.app's
prepare finds the save in place and the mods checked minutes ago.

Each world's progress is kept in a small file, so a run cut short by quitting Connect shows as
"didn’t finish" with the reason after the next start, never as a run that is still going.
"""

import json
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QObject, QTimer, Signal

from .. import ready
from ..preparation_io import PrepareError, trouble
from ..world_handoff import HandoffError

STEPS = (
    ("Latest save found", "Connect asks Sharever which save is the world’s newest one."),
    ("Copied to this PC", "The newest save comes from a crew PC that has it. Usually under a minute; a big world "
                          "can take a few."),
    ("Verified", "Connect checks the whole save, so a damaged copy is never used."),
    ("Set up on this PC", "The save becomes this PC’s copy of the world. The one it replaces stays as a backup."),
    ("Server files ready", "The ARK server files are downloaded and checked on this PC."),
    ("Mods ready", "The world’s mods are downloaded for the server and up to date with the Steam Workshop."),
    ("Password ready", "The world’s server password came with the save, so friends can join with it."),
    ("This PC can host", "Nothing else runs here that would stop the world from starting."),
)
PLACES = (("Save", "search"), ("Copy", "update"), ("Check", "shield"), ("Set up", "save"), ("Server", "pc"),
          ("Mods", "puzzle"), ("Password", "lock"), ("Ready", "okc"))
LATEST, COPIED, VERIFIED, IN_PLACE, FILES, MODS, PASSWORD, CAN_HOST = range(len(STEPS))
TOTAL_TEXT = "Usually 1–3 minutes"
INTERRUPTED = "Connect was closed before it finished. Press Get ready to host again."
MODS_UNKNOWN_LIMIT = 3 * 60   # seconds Get ready to host waits to learn a world's mods
MODS_IDLE_LIMIT = 60          # seconds after a mods download ended without being ready or failing


def _summary_id(world):
    return str((world or {}).get("worldId") or "").lower()


class ReadyToHost(QObject):
    """One per Worlds page (ctx.ready_host). ``blocked()`` is why this PC can't host now ("" when it can);
    ``needs_password(world_id)`` is True when the world needs a server password this PC doesn't have."""

    changed = Signal()
    LATEST, COPIED, VERIFIED, IN_PLACE, FILES, MODS, PASSWORD, CAN_HOST = (
        LATEST, COPIED, VERIFIED, IN_PLACE, FILES, MODS, PASSWORD, CAN_HOST)

    def __init__(self, ctx, path, *, blocked=lambda: "", needs_password=lambda world_id: False, now=time.time,
                 parent=None):
        super().__init__(parent)
        self.ctx, self.path = ctx, Path(path) if path is not None else None
        self.blocked, self.needs_password, self.now = blocked, needs_password, now
        self.states = self._load()
        self.runs = {}   # world id -> {"world", "latest", "mods_asked"} while a run is going
        self.timer = None

    # The kept states ---------------------------------------------------------------------------
    def _load(self):
        if self.path is None:
            return {}
        try:
            data = json.loads(self.path.read_bytes()[:256 * 1024])
        except (OSError, ValueError):
            return {}
        states = {}
        for world_id, state in (data.get("worlds") or {}).items() if isinstance(data, dict) else ():
            if (not isinstance(state, dict) or state.get("state") not in ("working", "ready", "failed")
                    or type(state.get("step")) is not int or not 0 <= state["step"] < len(STEPS)):
                continue
            if state["state"] == "working":
                state = {**state, "state": "failed", "reason": INTERRUPTED}
            states[str(world_id).lower()] = {key: state.get(key) for key in ("state", "step", "reason", "name", "at")}
        return states

    def _save(self):
        if self.path is None:
            return
        staged = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as file:
                staged = Path(file.name)
                json.dump({"version": 1, "worlds": self.states}, file)
            os.replace(staged, self.path)
            staged = None
        except OSError:
            pass   # the card still shows it; only a restart forgets
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)

    def state(self, world_id):
        """{"state": "working" | "ready" | "failed", "step", "reason", "name", "at"} or None."""
        return self.states.get(str(world_id or "").lower())

    def working(self):
        """The world id of the run going on now, or None."""
        return next(iter(self.runs), None)

    def dismiss(self, world_id):
        if self.states.pop(str(world_id or "").lower(), None) is not None:
            self._save()
            self.changed.emit()

    def _set(self, world_id, state, step, reason=""):
        name = (self.runs.get(world_id) or {}).get("world", {}).get("name") or (self.states.get(world_id) or {}).get(
            "name") or "World"
        self.states[world_id] = {"state": state, "step": step, "reason": reason, "name": name, "at": self.now()}
        self._save()
        self.changed.emit()

    # The row -----------------------------------------------------------------------------------
    def row_text(self, world):
        """"Ready to host ✓ · save from 22:14" while the world's ticket is fresh, else ""."""
        world_id = _summary_id(world)
        crew = getattr(self.ctx, "crew", None)
        install = crew.install() if crew is not None else None
        if not world_id or install is None or world_id in self.runs:
            return ""
        ticket = ready.read_ticket(install, world_id)
        known = (getattr(crew, "known", {}) or {}).get(world_id)
        latest = known.get("latest") if isinstance(known, dict) and "latest" in known else known
        sha = latest.get("sha256") if isinstance(latest, dict) else None
        revision = world.get("revision") if type(world.get("revision")) is int else None
        if ready.stale_reason(ticket, latest_sha=sha, revision=revision, now=self.now()) is not None:
            return ""
        return ready.ready_text(ticket)

    # The run -----------------------------------------------------------------------------------
    def begin(self, world):
        """Start getting ``world`` (a sharever.app list entry) ready. False while another run goes on."""
        world_id = _summary_id(world)
        social, crew = getattr(self.ctx, "social", None), getattr(self.ctx, "crew", None)
        if not world_id or self.runs or social is None or crew is None:
            return False
        self.runs[world_id] = {"world": dict(world), "latest": None, "mods_asked": False}
        self._set(world_id, "working", LATEST)

        def listed(reply, error, code):
            if world_id not in self.runs:
                return
            if error:
                self._fail(world_id, LATEST, error)
                return
            from .web_worlds import ever_saved, newest_save
            latest = newest_save(reply)
            remember = getattr(crew, "remember", None)
            if callable(remember):
                remember(world_id, latest, world.get("hostName"), ever_saved(reply, world),
                             online=world.get("hostOnline"))
            self.runs[world_id]["latest"] = latest
            if latest is None:
                self._set(world_id, "working", FILES)   # never saved: nothing to copy, it starts fresh
                self.tick()
            elif latest.get("held") is False and crew.lost(world_id, latest):
                from ..crew_hosting import LOST
                self._fail(world_id, LATEST, f"{LOST}. Press Start to see what you can do.")
            else:
                self._copy(world_id, latest)

        if not social.call("worlds/snapshots", {"worldId": world_id}, listed, "check this world’s saves"):
            self._fail(world_id, LATEST, "Sign in to Sharever first.")
            return True
        self._ensure_timer()
        return True

    def _ensure_timer(self):
        if self.timer is None:
            try:
                self.timer = QTimer(self)
                self.timer.setInterval(500)
                self.timer.timeout.connect(self.tick)
            except RuntimeError:
                return
        if not self.timer.isActive():
            self.timer.start()

    def _fail(self, world_id, step, reason):
        self.runs.pop(world_id, None)
        self._set(world_id, "failed", step, reason or "Connect couldn’t finish this step.")

    def _copy(self, world_id, latest):
        crew = self.ctx.crew
        if crew.has_save(world_id, latest["sha256"]):
            self._place(world_id, latest)
            return
        self._set(world_id, "working", COPIED)

        def fetched(error, code):
            if world_id not in self.runs:
                return
            if error:
                self._fail(world_id, COPIED, error)
            else:
                self._place(world_id, latest)

        if not crew.fetch_latest(world_id, latest, fetched):
            self._fail(world_id, COPIED, "Connect is already getting a save or starting a world. Try again in a "
                                         "moment.")

    def _place(self, world_id, latest):
        self._set(world_id, "working", VERIFIED)

        def placed(package, error):
            if world_id not in self.runs:
                return
            if error is not None:
                self._fail(world_id, VERIFIED if "intact" in str(error) or "different" in str(error) else IN_PLACE,
                           str(error) if isinstance(error, (HandoffError, PrepareError)) and str(error) else trouble(
                               error, "Connect couldn’t use the save."))
                return
            self._set(world_id, "working", FILES)
            self.tick()

        if not self.ctx.crew.put_in_place(world_id, latest, placed):
            self._fail(world_id, IN_PLACE, "Connect is busy with another step. Try again in a moment.")

    def tick(self):
        """Move the run on from Server files ready (the steps that wait on mods or this PC)."""
        for world_id in list(self.runs):
            state = self.states.get(world_id) or {}
            if state.get("state") != "working" or state.get("step", 0) < FILES:
                continue
            self._advance(world_id)
        if not self.runs and self.timer is not None:
            self.timer.stop()

    def _advance(self, world_id):
        from ..social_qt import is_gone
        if is_gone(getattr(self.ctx, "social", None), world_id):   # deleted, or left: nothing to get ready for
            self.runs.pop(world_id, None)
            self.dismiss(world_id)
            return
        run = self.runs[world_id]
        world, crew = run["world"], self.ctx.crew
        install = crew.install()
        if install is None:
            self._fail(world_id, FILES, "Download the ARK server files on this PC first: press Get this PC ready "
                                        "on Worlds.")
            return
        versions = {}
        if (world.get("modsCount") or 0) > 0:
            self._set_quiet(world_id, MODS)
            mods = getattr(self.ctx, "client_mods", None)
            if mods is None:
                self._fail(world_id, MODS, "This Connect can’t download mods for the server.")
                return
            host_too = getattr(mods, "host_too", None)
            if callable(host_too):
                host_too(world_id)
            mods.track([(world_id, world.get("name") or "This world")],
                       set(getattr(mods, "hosted", ()) or ()) | {world_id})
            server = mods.server(world_id)
            waited = self.now() - run.setdefault("mods_since", self.now())
            if server is None:
                if waited > MODS_UNKNOWN_LIMIT:   # never waits for good (0.4.8)
                    self._fail(world_id, MODS, "Connect couldn’t find out which mods this world uses. Check your "
                                               "connection, then try again.")
                return   # the world's mods aren't known yet: the next tick looks again
            if server.error:
                self._fail(world_id, MODS, server.error)
                return
            if not server.ready:
                if server.job is None and not run["mods_asked"]:
                    run["mods_asked"] = True
                    mods.download(world_id, "server")
                elif server.job is None:
                    # The download ended, yet the mods aren't ready and no error came: it stopped.
                    offer, coming = getattr(mods, "offer_of", None), getattr(mods, "under_way", None)
                    if world_id in getattr(mods, "fresh_downloads", ()) or callable(coming) \
                            and coming(world_id, "server") is True:
                        if world_id in getattr(mods, "fresh_downloads", ()):
                            run.setdefault("list_since", self.now())
                            if self.now() - run["list_since"] > MODS_UNKNOWN_LIMIT:
                                self._fail(world_id, MODS, "Connect couldn’t find out which mods this world uses. "
                                                           "Check your connection, then try again.")
                        return   # it waits its turn, or for the world's newest list
                    if callable(offer) and offer(world_id, "server"):
                        self._fail(world_id, MODS, "The mods download is paused. Press Try again to go on with it.")
                        return
                    run.setdefault("mods_idle", self.now())
                    if self.now() - run["mods_idle"] > MODS_IDLE_LIMIT:
                        self._fail(world_id, MODS, "The mods download stopped before it finished. Try again.")
                else:
                    run.pop("mods_idle", None)
                return
            versions = mods.server_versions(world_id)
        self._set_quiet(world_id, PASSWORD)
        if self.needs_password(world_id):
            self._fail(world_id, PASSWORD, "This world has a server password that didn’t come with the save. Set "
                                           "it on its Settings tab, then try again.")
            return
        reason = self.blocked()
        if reason:
            self._fail(world_id, CAN_HOST, reason)
            return
        latest = run["latest"] or {}
        ready.write_ticket(install, world_id, sha256=latest.get("sha256"), epoch=latest.get("hostEpoch"),
                           revision=world.get("revision") if type(world.get("revision")) is int else None,
                           mods=versions, saved_at=latest.get("savedAt"), now=self.now())
        self.runs.pop(world_id, None)
        self._set(world_id, "ready", CAN_HOST)
        toast = getattr(self.ctx, "toast", None)
        if callable(toast):
            toast(f"{world.get('name') or 'The world'} is ready to host",
                  "Press Start when your crew wants to play. It only has to start the server now.", "success")

    def _set_quiet(self, world_id, step):
        state = self.states.get(world_id) or {}
        if state.get("step") != step or state.get("state") != "working":
            self._set(world_id, "working", step)
