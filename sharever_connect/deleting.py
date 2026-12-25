"""Delete a world everywhere in one go (0.5.4, the owner: he had to delete a world twice).

The order never changes: a checked backup of this PC's save (it is under Recently deleted afterwards), then the world in
the account, then this PC's copy. When sharever.app says no, or can't be asked, nothing on this PC is removed.

Each world on its way is kept in a small file, so a Connect that closes in between finishes by itself at the next
start. There it looks first: a world that is gone from the account only loses its copy here, and one that changed or runs
since the player confirmed isn't deleted any more. A delete belongs to the account that asked for it.

Everything here runs on the UI thread; the disk and sharever.app are asked through ``spawn``, ``job`` and ``call``.
"""

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .preparation_io import PrepareError

log = logging.getLogger(__name__)

ACCOUNT, ASKED, HERE = "account", "asked", "here"   # what comes next; ASKED: the answer was lost, so it is only looked up
GONE, THERE = "gone", "there"
RUNS = ("running", "live", "starting", "preparing", "stopping")
# sharever.app's clear no: the world is still there. Any other error may have come after it was deleted.
REFUSED = ("forbidden", "invalid_request", "conflict", "fenced", "rate_limited", "unauthorized", "not_asked")
KEPT = 32
LOOK_AGAIN, TRY_AGAIN = 30.0, 10.0   # s

BACKING_UP = "Keeping a backup of its save…"
ASKING = "Deleting the world from your account…"
REMOVING = "Removing it from this PC…"
SIGN_IN = "Sign in to Sharever first. Nothing was deleted."
UNDER_WAY = "This world is being deleted already."
BUSY = "Connect is busy with another task. Nothing was deleted. Try again in a moment."
NO_FILE = "Connect couldn’t write to this PC’s drive. Nothing was deleted."
NO_BACKUP = "Connect couldn’t back up its save. Nothing was deleted."
NO_LINK = "Connect can’t reach Sharever right now. Nothing was deleted. Try again in a moment."
NOT_READ = "Connect couldn’t read the worlds on this PC. Nothing was deleted. If this stays, restart Connect."
STILL_HERE = "You signed in again since then. If it’s still in your Worlds list, delete it again."
NO_ANSWER = ("Sharever didn’t answer, so nothing was removed from this PC. If the world is gone from your account, "
             "Connect removes it here too.")
STARTED = "It’s being played or started. Nothing was deleted."
CHANGED = "It changed after you chose Delete, so nothing was deleted. Try again if you still want to."
KEPT_HERE = "Its save is under Recently deleted on this PC."
FOR_ALL = "It’s gone for everyone."
LATER = "It’s gone from your account. Its copy on this PC goes as soon as Connect isn’t busy."


@dataclass(frozen=True)
class Seen:
    """What sharever.app says about one world: GONE, THERE or "" (not known), and its row in worlds/list."""

    state: str = ""
    row: dict = None


def look_up(client, world_id):
    """Is the world still in the account? GONE only when the list doesn't name it and sharever.app says so when asked for
    it. Off the UI thread."""
    try:
        rows = client.parity("worlds/list", {})["worlds"]
        row = next((row for row in rows if str(row.get("worldId") or "").lower() == world_id), None)
        if row is not None:
            return Seen(THERE, row)
        client.parity("worlds/get", {"worldId": world_id})
    except Exception as error:   # noqa: BLE001 - no clear answer is no answer
        if (getattr(error, "code", None), getattr(error, "status", None)) == ("not_found", 404):
            return Seen(GONE)
        return Seen()
    return Seen(THERE, {})


def runs(row):
    """Does the world run or start somewhere? Its stored status says so until its PC tells that it stopped, also when
    effectiveStatus is "stuck" because the answer to Stop got lost."""
    row = row or {}
    return row.get("status") in ("running", "live", "stopping") \
        or (row.get("effectiveStatus") or row.get("status")) in RUNS


def stamp_of(row):
    """What tells that a world changed: when sharever.app last changed its record, who hosts it, and its revision."""
    return "|".join(str((row or {}).get(key) or "") for key in ("updatedAt", "hostDeviceId", "revision"))


class Deletions:
    """``engine``: the hosting engine (worlds, keep_before_delete, delete_world). ``job(work, done)``: ``work`` as a
    hosting step, ``done(result, error)`` after it; False while another step runs. ``call(world_id, name, then)``:
    worlds/delete, ``then(reply, words, code)``; False when it can't be asked. ``look(world_id)``: Seen, off the UI
    thread. ``spawn(work, done)``. ``account()``: the key of the account signed in, or None. ``on_gone(world_id)``: it
    just left the account. ``say(title, body, tone)``: a message, for an end that no window shows. ``known()``: whether
    this PC's worlds are read; before that "no copy here" would only mean "not read yet". ``idle()``: whether a hosting
    step could run now. ``starts(world_id)``: whether this PC is starting that world."""

    def __init__(self, path, engine, job, call, look, spawn, account, on_gone=lambda world_id: None,
                 say=lambda *words: None, now=time.monotonic, known=lambda: True, idle=lambda: True, starts=lambda world_id: False):
        self.path, self.engine = Path(path), engine
        self.job, self.call, self.look, self.spawn = job, call, look, spawn
        self.account, self.on_gone, self.say, self.now, self.known = account, on_gone, say, now, known
        self.idle, self.starts = idle, starts
        self.entries = {}   # world id -> {"worldId", "key", "name", "account", "stamp", "step"}
        self.busy = set()   # worlds with a step under way
        self.next = {}      # world id -> when tick looks at it again
        self.tells = {}     # world id -> tell(state, words) of the window that shows it
        self.closed = False
        self._lock = threading.Lock()
        self._asked = self._on_disk = 0
        self._unwritten = False   # the last write failed: a delete that was called off must not wait on the disk
        self._load()

    # On disk
    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        items = data.get("worlds") if isinstance(data, dict) and data.get("version") == 1 else None
        for item in items if isinstance(items, list) else ():
            names = ("worldId", "key", "name", "account", "stamp", "step")
            if (not isinstance(item, dict) or not all(isinstance(item.get(name), str) for name in names)
                    or not item["worldId"] or item["step"] not in (ACCOUNT, ASKED, HERE)):
                log.warning("A world being deleted couldn't be read, so it was dropped: nothing is deleted")
            elif len(self.entries) < KEPT:
                self.entries[item["worldId"]] = {name: item[name] for name in names}

    def _save(self, then=None):
        """Write the list. ``then(ok)`` once it is on disk, or couldn't be written."""
        self._asked += 1
        asked, text = self._asked, self._text()

        def put():
            with self._lock:
                self._put_locked(asked, text)

        def done(_result, error):
            if asked == self._asked:
                self._unwritten = error is not None   # tick writes it again
            if error is not None:
                log.warning("The worlds being deleted couldn't be written: %s", type(error).__name__)
            if then is not None:
                then(error is None)

        self.spawn(put, done)

    def _text(self):
        return json.dumps({"version": 1, "worlds": list(self.entries.values())})

    def _put_locked(self, asked, text):
        if asked < self._on_disk:
            return   # a newer list is there already
        self.path.parent.mkdir(parents=True, exist_ok=True)
        staged = self.path.with_name(self.path.name + ".tmp")
        with open(staged, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(staged, self.path)   # the old list or the new one, never half
        self._on_disk = asked

    # The way
    def under_way(self, world_id):
        return str(world_id or "").lower() in self.busy

    def holds_start(self, world_id):
        """Start was pressed. True while the world is being deleted. A delete from before a restart that still waits is
        called off: the player wants to play the world."""
        world_id = str(world_id or "").lower()
        if world_id in self.busy:
            return True
        if (self.entries.get(world_id) or {}).get("step") == ACCOUNT:
            log.info("A world that waited to be deleted is started: it isn't deleted")
            self._forget(world_id)
        return False

    def start(self, world_id, key, name, row, tell):
        """The player confirmed it. ``key``: the key a copy on this PC has, if there is one, ``name``: its name
        on sharever.app to the letter, ``row``: its row there. ``tell(state, words)``: "working", "failed" or "done".
        Returns why it can't begin, or ""."""
        world_id = str(world_id).lower()
        if world_id in self.busy:
            return UNDER_WAY
        account = self.account()
        if not account:
            return SIGN_IN
        if not self.known():
            return NOT_READ
        self.entries.pop(world_id, None)
        while len(self.entries) >= KEPT:
            self.entries.pop(next(iter(self.entries)))
        self.entries[world_id] = {"worldId": world_id, "key": str(key or ""), "name": str(name), "account": account,
                                  "stamp": stamp_of(row), "step": ACCOUNT}
        self.busy.add(world_id)
        self.tells[world_id] = tell
        self._save(lambda ok: self._backup(world_id) if ok else self._not_deleted(world_id, NO_FILE))
        return ""

    def _tell(self, world_id, state, words=""):
        """True when a window shows it."""
        tell = self.tells.get(world_id)
        try:
            return tell is not None and tell(state, words) is True
        except Exception:   # noqa: BLE001 - a window that is gone never stops the way
            log.exception("A window couldn't show that a world is being deleted")
            return False

    def _forget(self, world_id):
        self.entries.pop(world_id, None)
        self.busy.discard(world_id)
        self.next.pop(world_id, None)
        self._save()   # until this is on disk the next start would go on with it: tick and close see to that
        return self.tells.pop(world_id, None)

    def _not_deleted(self, world_id, words):
        name = self.entries[world_id]["name"]
        shown = self._tell(world_id, "failed", words)
        self._forget(world_id)
        if not shown:
            self.say(f"{name} wasn’t deleted", words, "warning")

    def _later(self, world_id, seconds):
        self.busy.discard(world_id)
        self.next[world_id] = self.now() + seconds

    def _here(self, world_id):
        key = self.entries[world_id]["key"]
        return key if key in self.engine.worlds else ""

    def _backup(self, world_id):
        key = self._here(world_id)
        if not key:
            self._ask(world_id)
            return
        self._tell(world_id, "working", BACKING_UP)

        def done(_result, error):
            if error is None:
                self._ask(world_id)
            else:
                self._not_deleted(world_id, f"{error} Nothing was deleted." if isinstance(error, PrepareError)
                                  else NO_BACKUP)

        if not self.job(lambda: self.engine.keep_before_delete(key), done):
            self._put_off(world_id, BUSY)

    def _put_off(self, world_id, words):
        """It can't go on now: the player who waits for it is told, one from before a restart is tried again."""
        if world_id in self.tells:
            self._not_deleted(world_id, words)
        else:
            self._later(world_id, TRY_AGAIN)

    def _ask(self, world_id):
        if self.closed:
            return   # the next start goes on from here
        self._tell(world_id, "working", ASKING)
        entry = self.entries[world_id]

        def answered(_reply, words, code):
            if not words:
                self._gone(world_id)
            elif code in REFUSED:
                self._not_deleted(world_id, f"{words} Nothing was deleted.")
            else:   # it may have been deleted all the same
                self.spawn(lambda: self.look(world_id), lambda seen, _error: self._looked(world_id, seen, words))

        if entry["account"] != self.account():
            self._put_off(world_id, SIGN_IN)
        elif self.call(world_id, entry["name"], answered) is False:
            self._put_off(world_id, NO_LINK)

    def _looked(self, world_id, seen, words):
        state = getattr(seen, "state", "")
        if state == GONE:
            self._gone(world_id)
        elif state == THERE:
            self._not_deleted(world_id, f"{words} Nothing was deleted.")
        else:
            self.entries[world_id]["step"] = ASKED
            self._save()
            if not self._tell(world_id, "failed", NO_ANSWER):
                self.say(f"{self.entries[world_id]['name']} may not be deleted", NO_ANSWER, "warning")
            self.tells.pop(world_id, None)
            self._later(world_id, LOOK_AGAIN)

    def _gone(self, world_id):
        self.entries[world_id]["step"] = HERE
        self._save()
        try:
            self.on_gone(world_id)
        except Exception:   # noqa: BLE001 - a page that can't redraw never stops the way
            log.exception("A page couldn't take a deleted world off")
        self._remove(world_id)

    def _remove(self, world_id):
        key = self._here(world_id)
        if not key:
            self._finish(world_id)
            return
        self.busy.add(world_id)
        self._tell(world_id, "working", REMOVING)

        def done(kept, error):
            if error is None or not self._here(world_id):
                self._finish(world_id, kept is True)
            else:
                log.warning("A deleted world's copy stays on this PC for now: %s", type(error).__name__)
                self._wait(world_id)

        if self.closed or not self.job(lambda: self.engine.delete_world(key), done):
            self._wait(world_id)

    def _wait(self, world_id):
        """Its copy here can't go now: said once, then tried again quietly."""
        if world_id in self.tells and not self._tell(world_id, "done", LATER):
            self.say(f"{self.entries[world_id]['name']} is deleted", LATER, "info")
        self.tells.pop(world_id, None)
        self._later(world_id, TRY_AGAIN)

    def _finish(self, world_id, kept=False):
        """``kept``: a save of it is under Recently deleted now."""
        name, words = self.entries[world_id]["name"], KEPT_HERE if kept else FOR_ALL
        shown = self._tell(world_id, "done", words)
        self._forget(world_id)
        if not shown:
            self.say(f"{name} is deleted", words, "success")

    # After a restart, and what has to wait
    def tick(self):
        if self.closed:
            return
        if self._unwritten:
            self._unwritten = False
            self._save()
        if not self.known():
            return
        now = self.now()
        for world_id, entry in list(self.entries.items()):
            if world_id in self.busy or now < self.next.get(world_id, 0.0):
                continue
            if self._here(world_id) and not self.idle():
                continue   # its copy here can't be backed up or go now: sharever.app isn't asked for nothing
            if entry["step"] == HERE:   # gone from the account: only its copy here is left
                self._remove(world_id)
                continue
            account = self.account()
            if not account:
                continue   # signed out: it waits
            if account != entry["account"]:
                log.info("A world another sign-in was deleting stays: nothing is deleted")
                if self._here(world_id):
                    self.say(f"{entry['name']} is still on this PC", STILL_HERE, "info")
                self._forget(world_id)
                continue
            self.busy.add(world_id)
            self.spawn(lambda world_id=world_id: self.look(world_id),
                       lambda seen, _error, world_id=world_id: self._again(world_id, seen))

    def _again(self, world_id, seen):
        entry, state = self.entries[world_id], getattr(seen, "state", "")
        if state == GONE:
            self._gone(world_id)
        elif state != THERE:
            self._later(world_id, LOOK_AGAIN)
        elif entry["step"] == ASKED:
            self._forget(world_id)   # the player was told that it wasn't deleted, and so it is
        elif runs(seen.row) or self.starts(world_id):
            self._not_deleted(world_id, STARTED)
        elif stamp_of(seen.row) != entry["stamp"]:
            self._not_deleted(world_id, CHANGED)
        else:
            self._backup(world_id)

    def close(self, wait=2.0):
        """Connect closes: a list that isn't on disk yet is written now, waiting at most ``wait`` seconds for a write
        under way. Else a delete the player was told didn't happen could go on at the next start."""
        self.closed = True
        if not self._unwritten and self._on_disk == self._asked or not self._lock.acquire(timeout=wait):
            return
        try:
            if self._on_disk < self._asked:
                self._put_locked(self._asked, self._text())
        except OSError as error:
            log.warning("The worlds being deleted couldn't be written at close: %s", type(error).__name__)
        finally:
            self._lock.release()
