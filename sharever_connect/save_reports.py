"""Tell sharever.app which crew saves exist (snapshots/report), so every crew PC knows the newest one.

sharever.app lists a world's saves (worlds/snapshots) only from these reports:

* the host reports each package it makes for its crew as role "source" (the newest save, its SHA-256,
  size and host epoch). Without it a crew PC never learns that a newer save exists, and never fetches it;
* a crew PC that received and verified that package reports it as role "crew_replica", naming the
  source report. That is how the host learns its crew has the last save ("copy sent to your crew ✓").

Reports wait in a small queue that survives a restart and goes out one at a time, with growing pauses
after a failure. sharever.app takes 20 reports an hour from one PC: a running world's saves are reported
at most every RUNNING_GAP, the final save after a stop always.
"""

import json
import logging
import os
import time
import uuid
from pathlib import Path

log = logging.getLogger("sharever_connect.save_reports")

RUNNING_GAP = 10 * 60          # a running world's save is reported at most this often
BACKOFF = (10, 30, 60, 120, 300, 600)
KEEP = 200                     # reported fingerprints remembered (newest)
CHECKPOINT_FIELDS = ("kind", "seq", "savedAt")   # 2.14, optional: sent only while sharever.app takes checkpoints


class SaveReports:
    """Runs on the UI thread. ``device`` has ``report_snapshot(payload, callback) -> bool``."""

    def __init__(self, device, file=None, *, now=time.time, on_change=lambda: None):
        self.device, self.file, self.now, self.on_change = device, Path(file) if file else None, now, on_change
        self.queue = []          # pending payloads, oldest first
        self.sources = {}        # sha256 -> snapshotId this PC reported as source
        self.copies = {}         # sha256 -> snapshotId this PC reported as crew_replica
        self.last_running = {}   # world id -> when a running world's save was last queued
        self.failures = 0
        self.next_try = 0.0
        self.sending = False
        self.problem = ""        # the last refusal, plain words, "" when fine
        self.log = None          # handover_log.HandoverLog: "sharever.app knows the newest save"
        self.waiting = []        # (world id, callback(ok)) for flush(): told once the world's reports went out
        self.floor = {}          # world id -> lowest host epoch sharever.app still takes reports for (epoch_now)
        # Crew checkpoints (2.14): True while sharever.app takes them. Off, a queued checkpoint is dropped and no
        # report carries the 2.14 fields, so an older site sees exactly what it always did.
        self.checkpoints = lambda: False
        self._load()

    # Queue ---------------------------------------------------------------------------------------
    def source(self, world_id, fingerprint, *, final=False, kind=None, seq=None):
        """Queue the host's newest package of ``world_id`` ({"sha256", "sizeBytes", "hostEpoch"}).

        ``kind`` "checkpoint" (2.14): a crew checkpoint taken during play, with its snapshot ``seq`` and the
        fingerprint's savedAt. It never replaces a queued final save's report, and it is never sent unless
        sharever.app takes checkpoints (``checkpoints``). ``seq`` on a final save goes along only then too."""
        world_id = str(world_id).lower()
        sha = fingerprint.get("sha256")
        checkpoint = kind == "checkpoint"
        if checkpoint and not self.checkpoints():
            return False
        if not sha or sha in self.sources or any(item["sha256"] == sha for item in self.queue):
            return False
        if self._too_old(world_id, fingerprint):
            return False
        now = self.now()
        if not final and not checkpoint and now - self.last_running.get(world_id, -RUNNING_GAP) < RUNNING_GAP:
            return False
        payload = self._payload(world_id, fingerprint, "source")
        if self.checkpoints() and type(seq) is int and seq >= 1:
            payload["seq"] = seq
            saved = fingerprint.get("savedAt")
            if isinstance(saved, str) and 1 <= len(saved) <= 40:
                payload["savedAt"] = saved
        if checkpoint:
            if "seq" not in payload or "savedAt" not in payload:
                return False
            payload["kind"] = "checkpoint"
        else:
            self.last_running[world_id] = now
        # A newer save of the same world replaces a source report that hasn't gone out yet; a checkpoint only an
        # older checkpoint.
        self.queue = [item for item in self.queue if not (item["role"] == "source" and item["worldId"] == world_id
                                                          and (not checkpoint or item.get("kind") == "checkpoint"))]
        self.queue.append(payload)
        self._changed()
        return True

    def crew_copy(self, world_id, fingerprint, source_snapshot_id):
        """Queue a verified crew copy of the save sharever.app knows as ``source_snapshot_id``."""
        world_id = str(world_id).lower()
        sha = fingerprint.get("sha256")
        if fingerprint.get("kind") == "checkpoint":
            return False   # 2.14: a checkpoint is never a crew copy (sharever.app answers such a report 404)
        if not sha or not source_snapshot_id or sha in self.copies or sha in self.sources:
            return False   # reported already, or this PC made that save itself
        if self._too_old(world_id, fingerprint):
            return False
        try:
            source_snapshot_id = str(uuid.UUID(str(source_snapshot_id)))
        except ValueError:
            return False
        if any(item["sha256"] == sha and item["role"] == "crew_replica" for item in self.queue):
            return False
        self.queue.append({**self._payload(world_id, fingerprint, "crew_replica"),
                           "sourceSnapshotId": source_snapshot_id})
        self._changed()
        return True

    def flush(self, world_id, callback):
        """Send ``world_id``'s queued reports now, then ``callback(True)`` once none is left, or
        ``callback(False)`` when one couldn't go out (it stays queued and goes out later). Right away when
        nothing is queued for it. Start uses this before it asks sharever.app again."""
        world_id = str(world_id).lower()
        if not self.pending(world_id):
            callback(True)
            return
        self.waiting.append((world_id, callback))
        self.next_try = 0.0
        self.tick()

    def _tell(self, failed_world=None):
        """Answer flush() callers: those whose world has nothing queued anymore, and ``failed_world``'s."""
        keep = []
        for world_id, callback in self.waiting:
            if not self.pending(world_id):
                ok = True
            elif world_id == failed_world:
                ok = False
            else:
                keep.append((world_id, callback))
                continue
            try:
                callback(ok)
            except Exception:   # noqa: BLE001
                log.exception("A save report waiter failed")
        self.waiting = keep

    def _too_old(self, world_id, fingerprint):
        try:
            return int(fingerprint.get("hostEpoch")) < self.floor.get(world_id, 0)
        except (TypeError, ValueError):
            return False

    def epoch_now(self, world_id, epoch):
        """sharever.app says ``world_id`` is at host epoch ``epoch``: reports for an older epoch are dropped,
        it would answer conflict to every one of them, and none is queued again (handover safety, 20 Dec:
        an old host never reports a save over the new host's, even before sharever.app's 409)."""
        world_id = str(world_id).lower()
        try:
            epoch = int(epoch)
        except (TypeError, ValueError):
            return
        self.floor[world_id] = max(epoch, self.floor.get(world_id, 0))
        stale = [item for item in self.queue if item["worldId"] == world_id and item["hostEpoch"] < epoch]
        if stale:
            self.queue = [item for item in self.queue if item not in stale]
            self._changed()
            self._tell()

    def reported(self, sha256):
        """True once sharever.app took a report of this save from this PC (either role)."""
        return sha256 in self.sources or sha256 in self.copies

    def pending(self, world_id=None):
        return [item for item in self.queue if world_id is None or item["worldId"] == str(world_id).lower()]

    @staticmethod
    def _payload(world_id, fingerprint, role):
        return {"contract": 2, "worldId": world_id, "hostEpoch": int(fingerprint["hostEpoch"]), "role": role,
                "sha256": str(fingerprint["sha256"]).lower(), "sizeBytes": int(fingerprint["sizeBytes"])}

    # Sending -------------------------------------------------------------------------------------
    def tick(self):
        """Send the oldest queued report when it's time (one in flight at a time)."""
        if self.sending or not self.queue or self.now() < self.next_try:
            return False
        if not self.checkpoints() and any(item.get("kind") == "checkpoint" for item in self.queue):
            # sharever.app doesn't take checkpoints (anymore): an older site would list one as the newest save.
            self.queue = [item for item in self.queue if item.get("kind") != "checkpoint"]
            self._changed()
            self._tell()
            if not self.queue:
                return False
        item = self.queue[0]
        report = getattr(self.device, "report_snapshot", None)
        if not callable(report):
            return False
        self.sending = True

        def answered(reply):
            self.sending = False
            error = getattr(reply, "error", None)
            body = getattr(reply, "body", None) or {}
            snapshot = body.get("snapshotId") if isinstance(body, dict) else None
            if not error and snapshot:
                self._done(item, snapshot)
                return
            if error in ("conflict", "forbidden", "not_found", "invalid_request", "protocol_error", "bad_answer"):
                # sharever.app won't ever take this one: another PC hosts the world now, or the save is old.
                log.info("A save report was refused (%s)", error)
                self.problem = {"conflict": "sharever.app has a newer host or save of this world.",
                                "forbidden": "This PC can’t report saves of this world anymore.",
                                "not_found": "sharever.app doesn’t know the save this copy came from.",
                                }.get(error, "sharever.app couldn’t read the report.")
                if error == "protocol_error":   # Connect's own check refused it: trying again never helps
                    log.warning("A save report didn’t fit the contract and was dropped")
                self._drop(item)
                return
            log.info("A save report didn’t go through (%s); Connect tries again", error or "no snapshot id")
            if item in self.queue:   # to the back: one report that keeps failing never holds up the others
                self.queue.remove(item)
                self.queue.append(item)
            self._retry(error or "network", getattr(reply, "retry_after", 0) or 0)
            self._tell(item["worldId"])

        try:
            payload = dict(item)
            if not self.checkpoints():
                for key in CHECKPOINT_FIELDS:   # what a 2.13 site always got
                    payload.pop(key, None)
            sent = report(payload, answered)
        except Exception:   # noqa: BLE001  never let a report break the UI loop
            log.warning("A save report couldn’t be sent")
            sent = False
        if not sent:
            self.sending = False
            self.next_try = self.now() + 5
            self._tell(item["worldId"])
            return False
        return True

    def _done(self, item, snapshot_id):
        target = self.sources if item["role"] == "source" else self.copies
        target[item["sha256"]] = str(snapshot_id)
        if item["role"] == "source" and self.log is not None and item.get("kind") != "checkpoint":
            try:
                self.log.note(item["worldId"], "reported", "Your crew’s PCs can see it now", side="host",
                              sha256=item["sha256"])
            except Exception:   # noqa: BLE001
                log.exception("A handover step couldn’t be noted")
        self._drop(item)
        self.failures, self.next_try, self.problem = 0, 0.0, ""
        self._trim()
        self._changed()

    def _drop(self, item):
        if item in self.queue:
            self.queue.remove(item)
        self._changed()
        self._tell()

    def _retry(self, error, after=0):
        self.failures += 1
        self.next_try = self.now() + max(after, BACKOFF[min(self.failures, len(BACKOFF)) - 1])
        if error == "rate_limited":
            self.next_try = max(self.next_try, self.now() + 600)
        self.problem = "sharever.app couldn’t be reached. Connect tries again." if error != "rate_limited" else (
            "sharever.app asked Connect to wait a few minutes.")
        self._changed()

    def _trim(self):
        for table in (self.sources, self.copies):
            while len(table) > KEEP:
                table.pop(next(iter(table)))

    # Disk ----------------------------------------------------------------------------------------
    def _changed(self):
        self._save()
        try:
            self.on_change()
        except Exception:   # noqa: BLE001
            log.exception("Save report state could not be shown")

    def _load(self):
        if self.file is None:
            return
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get("version") != 1:
            return
        for key in ("sources", "copies"):
            table = data.get(key)
            if isinstance(table, dict):
                getattr(self, key).update({str(k): str(v) for k, v in table.items() if isinstance(k, str)})
        queue = data.get("queue")
        if isinstance(queue, list):
            self.queue = [item for item in queue if _valid(item)][:50]

    def _save(self):
        if self.file is None:
            return
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            staged = self.file.with_suffix(".tmp")
            staged.write_text(json.dumps({"version": 1, "queue": self.queue, "sources": self.sources,
                                          "copies": self.copies}), encoding="utf-8")
            os.replace(staged, self.file)
        except OSError:
            log.warning("Save reports couldn’t be written to disk")


def _valid(item):
    try:
        return (isinstance(item, dict) and item.get("contract") == 2 and item.get("role") in ("source", "crew_replica")
                and str(uuid.UUID(item["worldId"])) == item["worldId"] and type(item["hostEpoch"]) is int
                and isinstance(item["sha256"], str) and len(item["sha256"]) == 64 and type(item["sizeBytes"]) is int
                and (item["role"] == "source" or isinstance(item.get("sourceSnapshotId"), str))
                and (item["role"] == "source" or "kind" not in item))   # 2.14: a crew copy never names a kind
    except (KeyError, TypeError, ValueError):
        return False
