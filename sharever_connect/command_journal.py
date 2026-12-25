"""Durable, device-scoped command intent, outcomes and fencing."""

import hashlib
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field

from .ark_studio_config import Scope
from .device_protocol import ProtocolError, timestamp, validate
from .device_store import CurrentUserDPAPI
from .preparation_io import PrepareError
from .server_preparation import _check_path


class _ClaimsDPAPI(CurrentUserDPAPI):
    entropy = b"Sharever Connect v2.2 command claims"


WORLD_NAME_LIMIT = 64
_HIDDEN = frozenset("\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f")


def display_name(value):
    """A world name sent by the site as untrusted display text, or None: control and
    direction characters removed, whitespace trimmed, at most WORLD_NAME_LIMIT characters."""
    if not isinstance(value, str):
        return None
    value = "".join(char for char in value[:400]
                    if not (ord(char) < 32 or 0x7F <= ord(char) < 0xA0 or char in _HIDDEN))
    value = " ".join(value.split())[:WORLD_NAME_LIMIT].strip()
    return value or None


def _key(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Claim:
    command_id: str
    scope: Scope
    kind: str
    idempotency_digest: str
    issued_at: float
    expires_at: float
    token: str = field(repr=False)
    payload: object = field(repr=False)
    world_name: str | None = field(default=None, repr=False)

    @classmethod
    def parse(cls, body):
        body = validate("ClaimEnvelope", body)
        if body["command"] is None:
            return None
        data = validate("CommandEnvelope", body["command"])
        try:
            issued, expires = timestamp(data["issuedAt"]), timestamp(data["expiresAt"])
            if issued >= expires:
                raise ProtocolError
            payload, world_name = data["payload"], None
            if isinstance(payload, dict) and "worldName" in payload:
                # Contract v2.3 "worldName": optional display text on any command. It is not part
                # of the command's own payload, which keeps its exact-key checks.
                payload = {key: value for key, value in payload.items() if key != "worldName"}
                world_name = display_name(data["payload"]["worldName"])
            return cls(str(uuid.UUID(data["commandId"])),
                       Scope(str(uuid.UUID(data["worldId"])), data["worldRevision"], data["hostEpoch"]),
                       data["type"], _key(data["idempotencyKey"]), issued, expires,
                       body["claimToken"], payload, world_name)
        except (ValueError, TypeError, PrepareError):
            raise ProtocolError from None


class CommandJournal:
    def __init__(self, path, *, protection=None):
        _check_path(path)
        for suffix in ("-wal", "-shm", "-journal"):
            _check_path(path.with_name(path.name + suffix))
        self.protection = protection if protection is not None else _ClaimsDPAPI()
        self.database = sqlite3.connect(path)
        self.database.row_factory = sqlite3.Row
        try:
            self.database.execute("PRAGMA journal_mode=DELETE")
            self.database.execute("PRAGMA synchronous=FULL")
            version, = self.database.execute("PRAGMA user_version").fetchone()
            if version == 0:
                self.database.executescript("""
                    BEGIN;
                    CREATE TABLE commands (
                        device TEXT NOT NULL, id TEXT NOT NULL, world TEXT NOT NULL,
                        epoch INTEGER NOT NULL, revision INTEGER NOT NULL, kind TEXT NOT NULL,
                        idem TEXT NOT NULL, token BLOB NOT NULL, expires REAL NOT NULL,
                        started_at REAL, finished_at REAL,
                        stage TEXT NOT NULL, outcome TEXT, detail TEXT,
                        attempts INTEGER NOT NULL DEFAULT 0, acknowledged INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY(device, id)
                    );
                    CREATE INDEX command_idempotency ON commands(device, idem);
                    CREATE TABLE fences (
                        device TEXT NOT NULL, world TEXT NOT NULL, epoch INTEGER NOT NULL,
                        revision INTEGER NOT NULL, superseded INTEGER NOT NULL,
                        PRIMARY KEY(device, world)
                    );
                    PRAGMA user_version=1;
                    COMMIT;
                """)
                version = 1
            if version == 1:
                self.database.executescript("""
                    BEGIN;
                    CREATE TABLE retired_epochs (world TEXT PRIMARY KEY, epoch INTEGER NOT NULL);
                    INSERT INTO retired_epochs
                    SELECT world, MAX(epoch) FROM fences WHERE superseded=1 GROUP BY world;
                    PRAGMA user_version=2;
                    COMMIT;
                """)
                version = 2
            if version == 2:
                # Host handovers (contract v2.2): one row per handover this device takes part in.
                self.database.executescript("""
                    BEGIN;
                    CREATE TABLE handovers (
                        device TEXT NOT NULL, id TEXT NOT NULL, world TEXT NOT NULL, role TEXT NOT NULL,
                        epoch INTEGER NOT NULL, stage TEXT NOT NULL, sha256 TEXT, size INTEGER,
                        snapshot TEXT, source_snapshot TEXT, package TEXT, detail TEXT,
                        updated_at REAL NOT NULL,
                        PRIMARY KEY(device, id)
                    );
                    PRAGMA user_version=3;
                    COMMIT;
                """)
            elif version != 3:
                raise sqlite3.DatabaseError("Unsupported command journal schema.")
            # Worlds deleted on sharever.app (contract v2, optional). A table of its own, outside the
            # versioned schema, so an older Connect still opens this journal.
            self.database.execute("CREATE TABLE IF NOT EXISTS deleted_worlds "
                                  "(world TEXT PRIMARY KEY, deleted_at TEXT NOT NULL)")
            self.database.commit()
        except BaseException:
            self.database.close()
            raise

    @contextmanager
    def _transaction(self):
        self.database.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.database.commit()
        except BaseException:
            self.database.rollback()
            raise

    def close(self):
        self.database.close()

    def row(self, device, command):
        return self.database.execute("SELECT * FROM commands WHERE device=? AND id=?", (device, command)).fetchone()

    def _fence(self, device, world):
        return self.database.execute("SELECT epoch,revision,superseded FROM fences WHERE device=? AND world=?",
                                     (device, world)).fetchone()

    def _store_fence(self, device, world, epoch, revision, superseded):
        self.database.execute("INSERT OR REPLACE INTO fences VALUES(?,?,?,?,?)",
                              (device, world, epoch, revision, superseded))

    def _retire(self, world, epoch):
        self.database.execute("INSERT INTO retired_epochs VALUES(?,?) ON CONFLICT(world) DO UPDATE "
                              "SET epoch=MAX(retired_epochs.epoch,excluded.epoch)", (world, epoch))

    def supersede(self, device, worlds):
        with self._transaction():
            for entry in worlds:
                world, epoch = entry["worldId"].lower(), entry["hostEpoch"]
                if type(epoch) is not int or not 1 <= epoch < 2**53:
                    raise ProtocolError
                self._retire(world, epoch)
                previous = self._fence(device, world)
                if previous is None or epoch >= previous["epoch"]:
                    revision = previous["revision"] if previous and epoch == previous["epoch"] else 0
                    self._store_fence(device, world, epoch, revision, 1)

    def superseded(self):
        return dict(self.database.execute("SELECT world,epoch FROM retired_epochs").fetchall())

    def mark_deleted(self, worlds):
        """Remember worlds sharever.app deleted, until it names one as there again (forget_deleted)."""
        rows = []
        for entry in worlds:
            world, deleted_at = entry["worldId"], entry["deletedAt"]
            if not isinstance(world, str) or not isinstance(deleted_at, str) or len(deleted_at) > 64:
                raise ProtocolError
            try:
                world = str(uuid.UUID(world))
            except ValueError:
                raise ProtocolError from None
            rows.append((world, deleted_at))
        if rows:
            with self._transaction():
                self.database.executemany("INSERT OR IGNORE INTO deleted_worlds VALUES(?,?)", rows)

    def forget_deleted(self, worlds):
        """These came back (0.5.6: sharever.app keeps a deleted world for 7 days)."""
        with self._transaction():
            self.database.executemany("DELETE FROM deleted_worlds WHERE world=?", [(world,) for world in worlds])

    def deleted(self):
        return dict(self.database.execute("SELECT world,deleted_at FROM deleted_worlds").fetchall())

    # Host handovers --------------------------------------------------------------------------
    def highest_epoch(self, device, world):
        """The highest hostEpoch this device has seen for ``world`` (0 when none)."""
        fence = self._fence(device, world)
        retired = self.database.execute("SELECT epoch FROM retired_epochs WHERE world=?", (world,)).fetchone()
        return max(fence["epoch"] if fence else 0, retired["epoch"] if retired else 0)

    def handover_blocker(self, device, world, epoch):
        """Why this device must not act on a handover at ``epoch``, or None.

        Lower than an epoch already seen: "stale_host_epoch". The world was superseded at or above
        it (it moved on): "host_fenced"."""
        retired = self.database.execute("SELECT epoch FROM retired_epochs WHERE world=?", (world,)).fetchone()
        if retired is not None and retired["epoch"] >= epoch:
            return "host_fenced"
        if epoch < self.highest_epoch(device, world):
            return "stale_host_epoch"
        return None

    def handover(self, device, handover):
        return self.database.execute("SELECT * FROM handovers WHERE device=? AND id=?", (device, handover)).fetchone()

    def handovers(self, device):
        return tuple(self.database.execute("SELECT * FROM handovers WHERE device=? ORDER BY updated_at", (device,)))

    def begin_handover(self, device, handover, world, role, epoch, now):
        """Record a handover the first time it is seen. Returns its row (an existing one is kept)."""
        with self._transaction():
            self.database.execute(
                "INSERT OR IGNORE INTO handovers(device,id,world,role,epoch,stage,updated_at) VALUES(?,?,?,?,?,'new',?)",
                (device, handover, world, role, epoch, now))
        return self.handover(device, handover)

    _HANDOVER_FIELDS = frozenset({"stage", "sha256", "size", "snapshot", "source_snapshot", "package", "detail"})

    def update_handover(self, device, handover, now, *, expect=None, **values):
        """Move a handover on. With ``expect``, only from that stage (so a step is never done twice)."""
        if not values or not set(values) <= self._HANDOVER_FIELDS:
            raise ValueError("Unknown handover field.")
        columns = ",".join(f"{name}=?" for name in values)
        query = f"UPDATE handovers SET {columns},updated_at=? WHERE device=? AND id=?"
        parameters = [*values.values(), now, device, handover]
        if expect is not None:
            query += " AND stage=?"
            parameters.append(expect)
        with self._transaction():
            return self.database.execute(query, parameters).rowcount == 1

    def blocker(self, device, scope):
        fence = self._fence(device, scope.world_id)
        if fence is None:
            return None
        if scope.epoch < fence["epoch"] or scope.epoch == fence["epoch"] and fence["superseded"]:
            return "stale_host_epoch"
        if scope.epoch == fence["epoch"] and scope.revision < fence["revision"]:
            return "stale_revision"
        return None

    def receive(self, device, claim, *, valid=True):
        """Commit before dispatch. A previously observed command can never execute again."""
        key, scope = claim.command_id, claim.scope
        with self._transaction():
            if self.row(device, key) is not None:
                return "seen"
            previous = self.database.execute("SELECT 1 FROM commands WHERE device=? AND idem=? LIMIT 1",
                                             (device, claim.idempotency_digest)).fetchone()
            blocker = self.blocker(device, scope)
            self.database.execute(
                "INSERT INTO commands(device,id,world,epoch,revision,kind,idem,token,expires,stage) "
                "VALUES(?,?,?,?,?,?,?,?,?,'received')",
                (device, key, scope.world_id, scope.epoch, scope.revision, claim.kind,
                 claim.idempotency_digest, self.protection.protect(claim.token.encode("ascii")), claim.expires_at),
            )
            if blocker:
                return blocker
            if previous:
                return "duplicate_command"
            if valid:
                self._store_fence(device, scope.world_id, scope.epoch, scope.revision, 0)
                if scope.epoch > 1:
                    self._retire(scope.world_id, scope.epoch - 1)
        return None

    def begun(self, device, command, now):
        with self._transaction():
            return self.database.execute(
                "UPDATE commands SET stage='executing', started_at=? WHERE device=? AND id=? AND stage='received'",
                (now, device, command)).rowcount == 1

    def finish(self, device, command, state, detail, now):
        with self._transaction():
            return self.database.execute(
                "UPDATE commands SET stage='finished', outcome=?, detail=?, finished_at=? "
                "WHERE device=? AND id=? AND stage IN ('received','executing')",
                (state, detail, now, device, command)).rowcount == 1

    def settle_interrupted(self, kinds, detail, now):
        """Report earlier interrupted commands of ``kinds`` (safe to call failed) as failed."""
        marks = ",".join("?" * len(kinds))
        with self._transaction():
            return self.database.execute(
                f"UPDATE commands SET stage='finished', outcome='failed', detail=?, finished_at=? "
                f"WHERE stage='uncertain' AND kind IN ({marks})", (detail, now, *kinds)).rowcount

    def recover_interrupted(self):
        """At launch: a request still "executing" was cut off when Connect last closed (a restart, an update, a
        crash). Its outcome is unknown, so it becomes uncertain, to be settled from what this PC sees now.
        Only one Connect runs at a time (runtime lock), so nothing else is executing. Returns how many."""
        with self._transaction():
            # Never begun (cut off between its arrival and its start): it didn't run, and sharever.app hears so.
            self.database.execute(
                "UPDATE commands SET stage='finished', outcome='rejected', detail='not_executed', finished_at=? "
                "WHERE stage='received'", (time.time(),))
            # Results not yet confirmed by sharever.app get a fresh try at every launch (a quit mid-send used up
            # their attempts before, and they were then never sent).
            self.database.execute("UPDATE commands SET attempts=0 WHERE stage='finished' AND acknowledged=0")
            return self.database.execute("UPDATE commands SET stage='uncertain' WHERE stage='executing'").rowcount

    def settle_unstarted(self, device, detail, now):
        """A web start whose outcome is unknown, while no world runs or starts on this PC: it didn't take
        effect. It is reported as not run ("rejected", late if need be): sharever.app then lifts its lock on
        the world and leaves it ready, so any crew PC can start it again ("failed" would mark the world as
        broken). A stop is never guessed. Returns how many were settled."""
        with self._transaction():
            return self.database.execute(
                "UPDATE commands SET stage='finished', outcome='rejected', detail=?, finished_at=? "
                "WHERE device=? AND kind='world.start' AND stage='uncertain' AND acknowledged=0",
                (detail, now, device)).rowcount

    def settle_idle(self, device, details, now):
        """Every other request whose outcome is unknown, while no world runs or starts on this PC (0.4.8):
        a stop did its job (nothing runs; the final save travels on its own), anything else (a save, a
        backup, settings, an admin command) is reported as failed so it can be asked again. ``details``:
        {"world.stop": text, "other": text}. Returns how many were settled."""
        with self._transaction():
            stopped = self.database.execute(
                "UPDATE commands SET stage='finished', outcome='succeeded', detail=?, finished_at=? "
                "WHERE device=? AND kind='world.stop' AND stage='uncertain' AND acknowledged=0",
                (details["world.stop"], now, device)).rowcount
            other = self.database.execute(
                "UPDATE commands SET stage='finished', outcome='failed', detail=?, finished_at=? "
                "WHERE device=? AND kind NOT IN ('world.start','world.stop') AND stage='uncertain' "
                "AND acknowledged=0", (details["other"], now, device)).rowcount
            return stopped + other

    def settle_started(self, device, world, epoch, detail, now):
        """A web start whose outcome Connect couldn't confirm in time, for a world now running and
        answering here with the same host epoch: it did succeed. Its result is then sent like any other
        (sharever.app accepts a late result for an uncertain command). Returns how many were settled."""
        with self._transaction():
            return self.database.execute(
                "UPDATE commands SET stage='finished', outcome='succeeded', detail=?, finished_at=? "
                "WHERE device=? AND world=? AND epoch=? AND kind='world.start' AND stage='uncertain' "
                "AND acknowledged=0", (detail, now, device, world, epoch)).rowcount

    def incomplete(self, device, command):
        with self._transaction():
            self.database.execute("UPDATE commands SET stage='uncertain' WHERE device=? AND id=? AND stage='executing'",
                                  (device, command))

    def result_rows(self, device):
        return tuple(self.database.execute(
            "SELECT * FROM commands WHERE device=? AND stage='finished' AND acknowledged=0 AND attempts<2 "
            "ORDER BY finished_at LIMIT 20", (device,)))

    def attempt(self, device, command):
        with self._transaction():
            self.database.execute("UPDATE commands SET attempts=attempts+1 WHERE device=? AND id=?", (device, command))

    def redo_attempt(self, device, command):
        with self._transaction():
            self.database.execute("UPDATE commands SET attempts=MAX(0,attempts-1) WHERE device=? AND id=?",
                                  (device, command))

    def defer_result(self, device, command):
        with self._transaction():
            self.database.execute("UPDATE commands SET attempts=2 WHERE device=? AND id=?", (device, command))

    def acknowledge(self, device, command):
        with self._transaction():
            self.database.execute("UPDATE commands SET acknowledged=1 WHERE device=? AND id=?", (device, command))

    def token(self, row):
        return self.protection.unprotect(row["token"]).decode("ascii")

    def reconcile_row(self, device, request):
        row = self.row(device, request["commandId"].lower())
        if (row is None or row["acknowledged"] or row["idem"] != _key(request["idempotencyKey"])
                or row["kind"] != request["type"] or row["world"] != request["worldId"].lower()):
            return None
        if row["stage"] == "received":
            outcome = "not_executed"
        elif row["stage"] == "finished":
            outcome = "not_executed" if row["outcome"] == "rejected" else row["outcome"]
        else:
            return None
        return {"commandId": row["id"], "claimToken": self.token(row),
                "outcome": outcome, "detail": row["detail"] or "not_executed"}
