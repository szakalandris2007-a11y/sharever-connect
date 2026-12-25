"""Real Windows end-to-end check of hosting, saves, safe stop and restore.

Uses Connect's own ArkHosting engine against a prepared managed install, with a
separate hosting record so a running Connect window and its worlds are not disturbed.

Usage: python scripts/e2e_world_saves.py RECORD_JSON [ROOT] [--remove-world] [--allow-firewall-changes]

    RECORD_JSON   a new hosting record of its own; never Connect's ark-local-worlds.json
    ROOT          the managed install (default %LOCALAPPDATA%\\Sharever\\Connect\\hosting)
    --remove-world
                  afterwards delete the test world this run created (its save folder, its
                  snapshots and the record), only once its server has stopped cleanly
    --allow-firewall-changes
                  let a start add or change Connect's firewall rules; by default the run stops
                  before any change and only uses rules that already match

Steps: start a new TheIsland world, manual save (snapshot A), Save and stop (pre-stop
snapshot B). Restore A: B already holds the current files, so it is the copy kept first.
Restore B: the restored A files are new, so a fresh pre-restore snapshot must be taken.
Restore A again, then start the world and check it plays A, then Save and stop. Every
restore verifies the chosen manifest, the files on disk, the copy kept first and the
restore history. The server is only ever stopped with Save and stop.

Prints timestamped steps and a final JSON summary. Never prints credentials. Exits 1
when a check fails.
"""

import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

from sharever_connect import ark_hosting, world_saves
from sharever_connect.ark_hosting import ArkHosting, Phase
from sharever_connect.ark_worlds import read_record

started = time.monotonic()
summary = {"checks": {}}

args = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
flags = {arg for arg in sys.argv[1:] if arg.startswith("--")}
if not args or flags - {"--remove-world", "--allow-firewall-changes"}:
    raise SystemExit(__doc__)
record = Path(args[0]).absolute()
root = Path(args[1]) if len(args) > 1 else Path(os.environ["LOCALAPPDATA"]) / "Sharever/Connect/hosting"
connect_record = Path(os.environ["LOCALAPPDATA"]) / "Sharever/Connect/state/ark-local-worlds.json"
if record == connect_record.absolute():
    raise SystemExit("Use a record of its own, not Connect's ark-local-worlds.json.")


def log(text):
    print(f"[{time.monotonic() - started:8.1f}s] {text}", flush=True)


def check(name, passed):
    summary["checks"][name] = bool(passed)
    log(f"{'PASS' if passed else 'FAIL'} {name}")


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def map_digest(snapshot):
    return next(digest for name, _, digest, _ in snapshot.files if name.casefold() == "theisland.ark")


def save_files(world):
    """The files a snapshot copies: the map's .ark, profiles and tribes (not ARK's dated backups)."""
    return {path.name: sha(path) for path in world.directory.iterdir()
            if path.name.casefold() == world.map.casefold() + ".ark"
            or path.suffix.casefold() in (".arkprofile", ".arktribe")}


if "--allow-firewall-changes" not in flags:
    def existing_rules_only(executable, ports, asking=None):
        if not ark_hosting.firewall.protected(executable, ports):
            raise SystemExit("Starting would add or change firewall rules. Rerun with --allow-firewall-changes "
                             "only if that is wanted.")
        summary["firewall_changed"] = False
    ark_hosting.firewall.ensure_rules = existing_rules_only


def wait_ready(host, limit=20 * 60):
    begin = time.monotonic()
    last = None
    while time.monotonic() - begin < limit:
        host.observe()
        evidence = host.evidence
        if (evidence.phase, evidence.message) != last:
            last = (evidence.phase, evidence.message)
            log(f"phase={evidence.phase.name} {evidence.message}")
        if evidence.phase in (Phase.READY, Phase.PLAYING):
            return time.monotonic() - begin
        if evidence.phase in (Phase.CRASHED, Phase.ATTENTION) and time.monotonic() - begin > 30:
            raise RuntimeError(f"Server did not become ready: {evidence.phase.name} {evidence.message}")
        time.sleep(2.5)
    raise RuntimeError("Timed out waiting for the world")


def timed(name, action):
    begin = time.monotonic()
    result = action()
    summary[name + "_seconds"] = round(time.monotonic() - begin, 1)
    log(f"{name}: {summary[name + '_seconds']}s -> phase={host.evidence.phase.name} {host.evidence.message!r}")
    return result


def restore_and_verify(label, chosen, *, fresh_copy_expected):
    """Restore snapshot ``chosen`` and check manifest, disk, the copy kept first and the history."""
    world = host.worlds[key]
    before = save_files(world)
    newest_before = world_saves.snapshots(world)[-1].seq
    timed(label, lambda: host.restore_snapshot(key, chosen.seq))
    world = host.worlds[key]
    after = world_saves.snapshots(world)
    by_seq = {item.seq: item for item in after}
    restored = by_seq.get(chosen.seq)
    check(f"{label}_snapshot_still_listed", restored is not None)
    manifest = json.loads((restored.path / world_saves.MANIFEST).read_text(encoding="utf-8"))
    check(f"{label}_manifest_identity", manifest["version"] == 1 and manifest["world"] == key
          and manifest["slot"] == world.slot and manifest["map"] == "TheIsland"
          and manifest["seq"] == chosen.seq and manifest["reason"] == chosen.reason)
    try:
        world_saves.verify(restored)
        verified = True
    except Exception:
        verified = False
    check(f"{label}_manifest_files_verify", verified)
    check(f"{label}_disk_matches_manifest",
          save_files(world) == {item["name"]: item["sha256"] for item in manifest["files"]})
    entry = json.loads((Path(world.install) / "worlds" / key / "history.jsonl")
                       .read_text(encoding="utf-8").splitlines()[-1])
    kept = by_seq.get(entry.get("pre_restore_seq"))
    check(f"{label}_history_records_restore", entry["event"] == "restore" and entry["seq"] == chosen.seq
          and kept is not None)
    check(f"{label}_files_before_restore_kept",
          kept is not None and {name: digest for name, _, digest, _ in kept.files} == before)
    if fresh_copy_expected:
        check(f"{label}_fresh_pre_restore_snapshot", kept is not None and kept.reason == "pre-restore"
              and kept.seq > newest_before and kept.seq == after[-1].seq)
    else:
        check(f"{label}_kept_copy_reused_newest", kept is not None and kept.seq == newest_before)
    check(f"{label}_message", host.evidence.phase == Phase.STOPPED and f"#{chosen.seq}" in host.evidence.message)
    summary[label] = {"restored_seq": chosen.seq, "kept_seq": kept.seq if kept else None,
                      "kept_reason": kept.reason if kept else None,
                      "snapshots": [(item.seq, item.reason) for item in after]}


def remove_test_world(world):
    """Delete only this run's world: its marker-verified save folder and its snapshot folder."""
    real = read_record(connect_record, {"worlds": []})
    if any(item.get("key") == world.key for item in real.get("worlds", [])):
        raise RuntimeError("Refusing to remove a world that Connect itself lists.")
    if read_record(world.directory / "sharever-world.json") != {"version": 1, "id": world.key, "map": world.map}:
        raise RuntimeError("The test world's folder could not be verified, so it was kept.")
    saves = Path(world.install) / "worlds" / world.key
    for folder, name in ((world.directory, world.slot), (saves, world.key)):
        if folder.is_symlink() or folder.name != name:
            raise RuntimeError("Unexpected test world folder, so it was kept.")
    shutil.rmtree(world.directory)
    if saves.exists():
        shutil.rmtree(saves)
    record.unlink(missing_ok=True)
    (record.parent / "startup-times.json").unlink(missing_ok=True)
    log(f"removed test world {world.key}")


host = ArkHosting(record, lambda evidence: None)
host.restore()
if host.worlds or host.run is not None:
    raise SystemExit("The record already holds a world. Use a fresh record file for a dedicated test world.")
key = None
failure = None
try:
    log("start new TheIsland world")
    timed("start_call", lambda: host.start(root, None, "TheIsland"))
    key = host.run.world
    world = host.worlds[key]
    summary["world_key"] = key
    summary["ports"] = {"game": host.run.ports.game, "query": host.run.ports.query}
    summary["ready_seconds"] = round(wait_ready(host), 1)
    map_file = world.directory / "TheIsland.ark"

    # Snapshot A: a manual save while the world runs.
    timed("manual_save", lambda: host.save())
    manual = world_saves.snapshots(host.worlds[key])[-1]
    summary["manual_snapshot"] = {"seq": manual.seq, "reason": manual.reason, "bytes": manual.size_bytes}
    check("manual_snapshot_reason", manual.reason == "manual")
    check("manual_map_matches_disk", map_digest(manual) == sha(map_file))

    # Snapshot B: Save and stop.
    timed("save_and_stop", lambda: host.save(stop=True))
    summary["stop_message"] = host.evidence.message
    check("stop_saved", host.saved_stop and host.run is None and host.evidence.phase == Phase.STOPPED)
    items = world_saves.snapshots(host.worlds[key])
    summary["snapshots_after_stop"] = [(item.seq, item.reason) for item in items]
    pre_stop = items[-1]
    check("pre_stop_snapshot_newer", pre_stop.reason == "pre-stop" and pre_stop.seq > manual.seq)
    check("pre_stop_map_matches_disk", map_digest(pre_stop) == sha(map_file))
    check("pre_stop_map_differs_from_manual", map_digest(pre_stop) != map_digest(manual))

    restore_and_verify("restore_older", manual, fresh_copy_expected=False)
    restore_and_verify("restore_newer", pre_stop, fresh_copy_expected=True)
    restore_and_verify("restore_older_again", manual, fresh_copy_expected=True)

    # The restored world starts and still plays snapshot A.
    log("start the same world again")
    timed("restart_call", lambda: host.start(root, key, "TheIsland"))
    summary["restart_ready_seconds"] = round(wait_ready(host), 1)
    check("restart_same_world", host.run.world == key)
    check("map_after_restart_still_restored", sha(map_file) == map_digest(manual))
    timed("final_save_and_stop", lambda: host.save(stop=True))
    summary["final_stop_message"] = host.evidence.message
    check("final_stop_saved", host.saved_stop and host.run is None)
    summary["final_snapshots"] = [(item.seq, item.reason) for item in world_saves.snapshots(host.worlds[key])]
except (Exception, SystemExit) as error:
    failure = f"{type(error).__name__}: {error}"
    log(f"stopped early: {failure}")
finally:
    if host.run is not None:
        log("a server is still running: Save and stop")
        try:
            host.save(stop=True)
        except Exception as error:
            summary["cleanup_stop_error"] = f"{type(error).__name__}: {error}"
            log("Save and stop failed; the server was left running and the world kept. Stop it from Connect.")
    if "--remove-world" in flags and key is not None:
        if host.run is None:
            try:
                remove_test_world(host.worlds[key])
                summary["test_world_removed"] = True
            except Exception as error:
                summary["test_world_removed"] = f"{type(error).__name__}: {error}"
        else:
            summary["test_world_removed"] = "kept: its server is still running"

summary["failure"] = failure
summary["passed"] = failure is None and all(summary["checks"].values())
summary["total_seconds"] = round(time.monotonic() - started, 1)
print("SUMMARY " + json.dumps(summary), flush=True)
sys.exit(0 if summary["passed"] else 1)
